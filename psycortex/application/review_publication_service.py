"""PLANO-DIFSEC E6, tasks 3, 4 and 6 — the analysis on the PR: its status, one comment per finding
and the summary at the top.

As defined by the tech lead on 2026-10-24, all of this is the *technical analysis*, never the
decision, which is a human's in PsyCortex:
- the `difsec/review` status says whether the analysis ran: `pending` while it runs, `succeeded`
  once it finished (whatever it found — the description says the human decision is still
  pending), `error` when it could not run. Never `failed` because of findings, and `succeeded`
  never means approved;
- the comments carry the hidden marker of their finding, so a re-analysis updates them instead
  of posting them again, and resolves the ones whose finding is gone. Debt gets no comment of its
  own, only its count in the summary.

Only with ConfiguracaoReview.PublicarNoAzure on (off by default); with it off, everything is still
computed and recorded, and nothing reaches the PR. Reading the PR (its reviewers' votes, for the
suppression flow) is not publishing and doesn't depend on it. Never affects a review's outcome.
"""

from __future__ import annotations

import logging

from psycortex.application import review_outcome_service, suppression_service
from psycortex.application.azure_devops_integration_service import config_enabled
from psycortex.application.system_warning_service import record_system_warning
from psycortex.container import get_azure_devops_client, get_repository_provider
from psycortex.domain.review_outcome import (
    MARCA_RESUMO,
    finding_key,
    format_finding,
    format_summary,
    marker_key,
    needs_comment,
)
from psycortex.infrastructure.vcs.azure_devops_url import parse_azure_devops_repo_url

logger = logging.getLogger(__name__)

PUBLICAR_CONFIG_KEY = "PublicarNoAzure"
STATUS_GENRE = "difsec"
STATUS_NAME = "review"


def _target(repos, demand_id: int) -> tuple | None:
    """(organization, azure project, repository id, PR id) of a PR-sourced demand."""
    demand = repos.demands.get(demand_id)
    if demand is None or not demand.external_reference:
        return None
    ref = demand.external_reference
    if not ref.get("repository_id") or not ref.get("pull_request_id"):
        return None
    project = repos.projects.get_by_id(demand.project_id)
    parsed = parse_azure_devops_repo_url((project.github_repo if project else "") or "")
    if parsed is None:
        return None
    organization, azure_project, _repo = parsed
    return organization, azure_project, ref["repository_id"], ref["pull_request_id"]


def publishing_enabled() -> bool:
    with get_repository_provider() as repos:
        return config_enabled(repos, PUBLICAR_CONFIG_KEY)


def _status(client, target: tuple, state: str, description: str) -> None:
    organization, azure_project, repository_id, pull_request_id = target
    client.create_pull_request_status(
        organization, azure_project, repository_id, pull_request_id, state=state, description=description[:400],
        genre=STATUS_GENRE, name=STATUS_NAME,
    )


def publish_started(demand_id: int) -> bool:
    """`pending` while the analysis runs. Returns whether anything was published."""
    with get_repository_provider() as repos:
        target = _target(repos, demand_id)
        enabled = config_enabled(repos, PUBLICAR_CONFIG_KEY)
    if target is None or not enabled:
        return False
    _status(get_azure_devops_client(), target, "pending", "Análise técnica do DifSec em andamento.")
    return True


def publish_failed(demand_id: int, motivo: str) -> bool:
    """`error`: the analysis could not run — says nothing about the code."""
    with get_repository_provider() as repos:
        target = _target(repos, demand_id)
        enabled = config_enabled(repos, PUBLICAR_CONFIG_KEY)
    if target is None or not enabled:
        return False
    _status(get_azure_devops_client(), target, "error", f"A análise técnica do DifSec não pôde ser concluída: {motivo}")
    return True


def refresh_suppression_votes(demand_id: int) -> int:
    """Reads the PR's reviewers and approves its pending suppressions when one approved the PR.
    Only reads Azure DevOps when there is something pending. Returns how many it approved."""
    from psycortex.application.review_baseline_service import pr_id_for

    with get_repository_provider() as repos:
        demand = repos.demands.get(demand_id)
        target = _target(repos, demand_id)
        if demand is None or target is None:
            return 0
        pr_id = pr_id_for(demand)
        if not any(s.pr_id == pr_id and not s.aprovada for s in repos.catalog.list_active_suppressions()):
            return 0
    organization, azure_project, repository_id, pull_request_id = target
    pr = get_azure_devops_client().get_repository_pull_request(organization, azure_project, repository_id, pull_request_id)
    if pr is None:
        return 0
    with get_repository_provider() as repos:
        approved = suppression_service.apply_votes(repos, pr_id, pr.get("reviewers") or [])
        execucao_id = repos.difsec.get_review_execution_id_for_demand(demand_id)
        if approved and execucao_id is not None:
            review_outcome_service.refresh_recommendation(repos, execucao_id)
        repos.commit()
    return approved


def _rules_text(repos) -> dict[str, tuple[str, str | None]]:
    return {r.regra_id: (r.remediacao, r.referencia) for r in repos.catalog.list_rules()}


def publish_analysis(demand_id: int) -> bool:
    """`succeeded` + summary + one comment per finding, idempotent. Returns whether it published."""
    with get_repository_provider() as repos:
        target = _target(repos, demand_id)
        enabled = config_enabled(repos, PUBLICAR_CONFIG_KEY)
        execucao_id = repos.difsec.get_review_execution_id_for_demand(demand_id)
        outcome = review_outcome_service.get_outcome(repos, execucao_id) if execucao_id is not None else None
        textos = _rules_text(repos)
    if target is None or outcome is None or not enabled:
        return False

    client = get_azure_devops_client()
    organization, azure_project, repository_id, pull_request_id = target
    threads = client.list_pull_request_threads(organization, azure_project, repository_id, pull_request_id)
    by_key: dict[str, tuple[int, int, str]] = {}
    summary: tuple[int, int] | None = None
    for thread in threads:
        for comment in thread.get("comments") or []:
            content = comment.get("content") or ""
            if MARCA_RESUMO in content:
                summary = (thread["id"], comment["id"])
            key = marker_key(content)
            if key:
                by_key[key] = (thread["id"], comment["id"], thread.get("status") or "")

    texto_resumo = format_summary(outcome.achados, outcome.commit_hash, demand_id, outcome.supressoes_pendentes)
    if summary:
        client.update_pull_request_comment(organization, azure_project, repository_id, pull_request_id, *summary, texto_resumo)
    else:
        client.create_pull_request_thread(organization, azure_project, repository_id, pull_request_id, texto_resumo)

    current: set[str] = set()
    for finding in outcome.achados:
        if not needs_comment(finding):
            continue
        key = finding_key(finding)
        if key in current:
            continue
        current.add(key)
        remediacao, referencia = textos.get(finding.regra_id or "", ("", None))
        texto = format_finding(finding, remediacao, referencia)
        if key in by_key:
            thread_id, comment_id, status = by_key[key]
            client.update_pull_request_comment(organization, azure_project, repository_id, pull_request_id, thread_id, comment_id, texto)
            if status.lower() in ("fixed", "closed", "wontfix", "bydesign"):
                client.set_pull_request_thread_status(organization, azure_project, repository_id, pull_request_id, thread_id, "active")
        else:
            client.create_pull_request_thread(
                organization, azure_project, repository_id, pull_request_id, texto,
                file_path=finding.arquivo, line=finding.linha,
            )
    for key, (thread_id, _comment_id, status) in by_key.items():
        if key not in current and status.lower() in ("active", "pending", ""):
            client.set_pull_request_thread_status(organization, azure_project, repository_id, pull_request_id, thread_id, "fixed")

    total = sum(outcome.contagem.values())
    _status(client, target, "succeeded", (
        f"Análise técnica concluída: {total} achado(s), {outcome.contagem['bloqueante']} bloqueante(s). "
        "Não é aprovação: a decisão é humana, no PsyCortex."
    ))
    return True


def publish_analysis_safely(demand_id: int, project_id: int | None = None) -> None:
    """The pipeline's hook, after the catalog checked the review."""
    try:
        refresh_suppression_votes(demand_id)
    except Exception as exc:  # noqa: BLE001 — never affects the review
        logger.exception("demand=%s: falha ao ler os votos do PR para as supressões", demand_id)
        record_system_warning("review_publication_service.refresh_suppression_votes", str(exc), project_id=project_id, demand_id=demand_id)
    try:
        publish_analysis(demand_id)
    except Exception as exc:  # noqa: BLE001 — never affects the review
        logger.exception("demand=%s: falha ao publicar a análise no PR", demand_id)
        record_system_warning("review_publication_service.publish_analysis", str(exc), project_id=project_id, demand_id=demand_id)


def publish_started_safely(demand_id: int, project_id: int | None = None) -> None:
    try:
        publish_started(demand_id)
    except Exception as exc:  # noqa: BLE001 — never affects the review
        logger.exception("demand=%s: falha ao publicar o status pending no PR", demand_id)
        record_system_warning("review_publication_service.publish_started", str(exc), project_id=project_id, demand_id=demand_id)


def publish_failed_safely(demand_id: int, motivo: str, project_id: int | None = None) -> None:
    try:
        publish_failed(demand_id, motivo)
    except Exception as exc:  # noqa: BLE001 — never affects the review
        logger.exception("demand=%s: falha ao publicar o status error no PR", demand_id)
        record_system_warning("review_publication_service.publish_failed", str(exc), project_id=project_id, demand_id=demand_id)


def publish_outdated(demand_id: int) -> bool:
    """`pending` again: the PR received commits after the analysis, which doesn't cover them."""
    with get_repository_provider() as repos:
        target = _target(repos, demand_id)
        enabled = config_enabled(repos, PUBLICAR_CONFIG_KEY)
    if target is None or not enabled:
        return False
    _status(get_azure_devops_client(), target, "pending",
            "Há commits depois da análise técnica do DifSec: refaça a análise no PsyCortex antes da decisão.")
    return True


def publish_outdated_safely(demand_id: int, project_id: int | None = None) -> None:
    try:
        publish_outdated(demand_id)
    except Exception as exc:  # noqa: BLE001 — never affects the review
        logger.exception("demand=%s: falha ao publicar o status de análise desatualizada no PR", demand_id)
        record_system_warning("review_publication_service.publish_outdated", str(exc), project_id=project_id, demand_id=demand_id)
