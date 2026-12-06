"""PLANO-DIFSEC E6 — finding the team's PRs on Azure DevOps by polling, and reviewing them.

Defined by the tech lead on 2026-10-24: no webhooks. Every IntervaloPollingMinutos (15) one cycle:
1. lists the active PRs of every repository configured in a DifSec project (Project.github_repo);
2. keeps the ones created by a member of the team — ConfiguracaoReview.EquipeRevisaoPr, the only
   place that list lives, matched against the creator's `uniqueName` (in this organization the
   person's e-mail; checked against the real API on 2026-10-24);
3. queues each PR's current source commit once (difsec.FilaRevisaoPr, unique key
   organization/project/repository/PR@commit): a new commit is a new review, the same commit is
   never reviewed twice, a superseded or no-longer-eligible one is dropped;
4. reviews at most ConcorrenciaRevisoesPr queued commits, concurrently, each one only once its
   PR's last push is MinutosEstabilidadeCommit (10) minutes old — what doesn't fit waits for the
   next cycle, so nothing piles up in memory;
5. records the cycle in difsec.CicloPollingPr (found, eligible, processed, ignored, failed, waiting).

A review is the existing one (code_review_service.submit_git_diff_review +
demand_service.run_pipeline_for_demand): it ends in needs_human_review for a person to decide in
PsyCortex. Nothing here approves, rejects or completes anything; the human decision is carried out
by azure_devops_integration_service, as before.

Overlap: a cycle runs only with the ConfiguracaoReview.PollingTravaAte lease (one conditional
UPDATE, so two processes can't both run one), each queued commit is claimed with a conditional
UPDATE too, and a failure in one PR is recorded on it and never stops the others; it's retried in a
later cycle, up to MAX_TENTATIVAS times.

Off by default: ConfiguracaoReview.PollingPrsAtivo = 'false' (and Settings.pr_polling_thread lets a
process opt out of the thread altogether).
"""

from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from psycortex.application.azure_devops_integration_service import config_enabled
from psycortex.application.system_warning_service import record_system_warning
from psycortex.container import get_azure_devops_client, get_repository_provider
from psycortex.domain.enums import DemandStatus
from psycortex.infrastructure.vcs.azure_devops_url import parse_azure_devops_repo_url

logger = logging.getLogger(__name__)

ATIVO_CONFIG_KEY = "PollingPrsAtivo"
EQUIPE_CONFIG_KEY = "EquipeRevisaoPr"
INTERVALO_CONFIG_KEY = "IntervaloPollingMinutos"
CONCORRENCIA_CONFIG_KEY = "ConcorrenciaRevisoesPr"
ESTABILIDADE_CONFIG_KEY = "MinutosEstabilidadeCommit"

INTERVALO_PADRAO = 15
CONCORRENCIA_PADRAO = 2
ESTABILIDADE_PADRAO = 10
MAX_TENTATIVAS = 3
# How long a cycle, and a review inside it, may hold its lease before another can take it over
# (the process died mid-way). A review is a few LLM rounds: well under this.
LEASE = timedelta(hours=2)
# The first cycle after startup waits this long, so a restart doesn't hit Azure DevOps at once.
ATRASO_INICIAL_SEGUNDOS = 60


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _int_config(repos, chave: str, padrao: int, minimo: int = 1) -> int:
    try:
        return max(minimo, int((repos.catalog.get_config(chave) or "").strip()))
    except (TypeError, ValueError):
        return padrao


def team(repos) -> frozenset[str]:
    """The team's e-mails, lower-cased. Empty (nothing eligible) when the key is missing or not
    a JSON list — never a guess."""
    raw = repos.catalog.get_config(EQUIPE_CONFIG_KEY)
    try:
        values = json.loads(raw) if raw else []
    except ValueError:
        logger.warning("ConfiguracaoReview.%s não é uma lista JSON — nenhuma PR é elegível", EQUIPE_CONFIG_KEY)
        return frozenset()
    if not isinstance(values, list):
        return frozenset()
    return frozenset(str(v).strip().lower() for v in values if str(v).strip())


def is_team_pr(pr: dict, members: frozenset[str]) -> bool:
    """By the creator's uniqueName — the e-mail/UPN Azure DevOps keeps for the identity. Not the
    display name (it changes, and two people can share one)."""
    return (pr.get("created_by_unique_name") or "").strip().lower() in members


def queue_key(organization: str, project: str, repository_id: str, pull_request_id: int, commit: str) -> str:
    return f"{organization}/{project}/{repository_id}/{pull_request_id}@{commit}".lower()


def demand_key(repository_id: str, pull_request_id: int, commit: str) -> str:
    """Demand.external_reference_key of a polled review: one demand per PR and commit."""
    return f"azure_devops:pr:{repository_id}:{pull_request_id}@{commit.lower()}"


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed


@dataclass
class CycleResult:
    executado: bool
    motivo: str | None = None
    ciclo_id: int | None = None
    encontradas: int = 0
    elegiveis: int = 0
    processadas: int = 0
    ignoradas: int = 0
    falhas: int = 0
    aguardando: int = 0
    erros: list[str] = field(default_factory=list)


def _targets(repos) -> list[tuple[str, str, str, str]]:
    """(project slug, organization, azure project, repository) for every configured project."""
    found = []
    for project in repos.projects.list_all():
        parsed = parse_azure_devops_repo_url(project.github_repo or "")
        if parsed:
            found.append((project.slug, *parsed))
    return found


def _awaiting_human(repos, demand_id: int | None) -> bool:
    demand = repos.demands.get(demand_id) if demand_id else None
    return bool(demand and demand.status in (str(DemandStatus.NEEDS_HUMAN_REVIEW), str(DemandStatus.PAUSED)))


def _discover(client, result: CycleResult, now: datetime) -> tuple[set[tuple[str, int]], set[str]]:
    """Queues the eligible PRs' current commits. Returns the (repository id, PR) still eligible
    and the organization/project pairs actually listed this cycle."""
    from psycortex.application import review_publication_service

    with get_repository_provider() as repos:
        members = team(repos)
        targets = _targets(repos)
    eligible: set[tuple[str, int]] = set()
    listed: set[str] = set()
    for slug, organization, azure_project, repository in targets:
        try:
            prs = client.list_active_pull_requests(organization, azure_project, repository)
        except Exception as exc:  # noqa: BLE001 — one repository failing must not stop the others
            logger.exception("polling: falha ao listar as PRs de %s/%s/%s", organization, azure_project, repository)
            result.erros.append(f"{organization}/{azure_project}/{repository}: {exc}")
            continue
        listed.add(f"{organization}/{azure_project}".lower())
        result.encontradas += len(prs)
        for pr in prs:
            if not is_team_pr(pr, members) or not pr.get("source_commit"):
                result.ignoradas += 1
                continue
            result.elegiveis += 1
            repository_id, number, commit = pr["repository_id"], int(pr["id"]), pr["source_commit"].lower()
            eligible.add((repository_id, number))
            key = queue_key(organization, azure_project, repository_id, number, commit)
            with get_repository_provider() as repos:
                if repos.difsec.get_queue_item(key) is not None:
                    continue
            try:
                push_em = _parse_date(client.get_last_push_date(organization, azure_project, repository_id, number))
            except Exception:  # noqa: BLE001 — without it, the commit counts from when DifSec first saw it
                push_em = None
            with get_repository_provider() as repos:
                added = repos.difsec.add_queue_item(
                    chave=key, projeto_slug=slug, organizacao=organization, projeto_azure=azure_project,
                    repositorio_id=repository_id, pr_numero=number, commit_hash=commit,
                    branch_origem=pr.get("source_branch") or "", branch_destino=pr.get("target_branch") or "",
                    criador=(pr.get("created_by_unique_name") or "")[:256], criador_id=pr.get("created_by_id") or None,
                    push_em=push_em,
                )
                if not added:
                    continue
                outdated = []
                for item in repos.difsec.list_queue_items():
                    if item.repositorio_id != repository_id or item.pr_numero != number or item.chave == key:
                        continue
                    if item.estado in ("pendente", "falhou"):
                        repos.difsec.set_queue_state(item.fila_id, "ignorada", f"superado pelo commit {commit[:8]}")
                    elif item.estado == "concluida" and _awaiting_human(repos, item.demanda_id):
                        outdated.append(item.demanda_id)
                repos.commit()
            for demand_id in outdated:
                # The analysis waiting for a human no longer covers the PR's code; the approval
                # path refuses it too (pull_request_divergence). Never re-decided automatically.
                record_system_warning(
                    "pr_polling_service", f"PR {number} recebeu o commit {commit[:8]} depois da análise desta demanda",
                    demand_id=demand_id,
                )
                review_publication_service.publish_outdated_safely(demand_id)
    return eligible, listed


def _close_stale(client, eligible: set[tuple[str, int]], targets_ok: set[str], result: CycleResult) -> None:
    """Queued commits of PRs that are no longer active or eligible are dropped; a PR completed or
    abandoned on Azure DevOps while its analysis waits for a human becomes a warning (once)."""
    warnings: list[tuple[str, int | None]] = []
    with get_repository_provider() as repos:
        items = repos.difsec.list_queue_items(("pendente", "falhou", "concluida"))
        for item in items:
            if f"{item.organizacao}/{item.projeto_azure}".lower() not in targets_ok:
                continue  # its repository couldn't be listed this cycle: no conclusion either way
            if (item.repositorio_id, item.pr_numero) in eligible:
                continue
            if item.estado in ("pendente", "falhou"):
                repos.difsec.set_queue_state(item.fila_id, "ignorada", "a PR não está mais ativa ou elegível")
            elif _awaiting_human(repos, item.demanda_id):
                repos.difsec.set_queue_state(
                    item.fila_id, "encerrada", "a PR saiu de ativa no Azure DevOps enquanto aguardava a decisão humana",
                    item.demanda_id,
                )
                warnings.append((
                    f"A PR {item.pr_numero} foi concluída ou abandonada no Azure DevOps enquanto aguardava a decisão humana no PsyCortex",
                    item.demanda_id,
                ))
            else:
                repos.difsec.set_queue_state(item.fila_id, "encerrada", "a PR não está mais ativa", item.demanda_id)
        repos.commit()
    for message, demand_id in warnings:  # after the commit: never inside a transaction still open
        record_system_warning("pr_polling_service", message, demand_id=demand_id)


def _existing_demand(repos, item):
    """A demand that already reviewed this PR at this commit — polled before, or created by the
    pre-existing PR-created webhook (key without the commit)."""
    demand = repos.demands.get_by_external_reference_key(demand_key(item.repositorio_id, item.pr_numero, item.commit_hash))
    if demand is not None:
        return demand
    webhook = repos.demands.get_by_external_reference_key(f"azure_devops:pr:{item.repositorio_id}:{item.pr_numero}")
    if webhook is not None and (webhook.analyzed_commit or "").lower() == item.commit_hash:
        return webhook
    return None


def review_item(fila_id: int) -> str:
    """Reviews one claimed queue item. Returns 'processada' or 'ignorada'; raises on failure."""
    from psycortex.application.code_review_service import submit_git_diff_review
    from psycortex.application.demand_service import redo_analysis, run_pipeline_for_demand

    with get_repository_provider() as repos:
        item = next(i for i in repos.difsec.list_queue_items() if i.fila_id == fila_id)
        existing = _existing_demand(repos, item)
    if existing is not None and existing.status != str(DemandStatus.FAILED):
        with get_repository_provider() as repos:
            repos.difsec.set_queue_state(fila_id, "concluida", "commit já revisado (demanda existente)", existing.id)
            repos.commit()
        return "ignorada"
    if existing is not None:
        redo_analysis(existing.id)  # a review of this commit failed before: redo the same demand
        demand_id = existing.id
    else:
        client = get_azure_devops_client()
        try:
            work_items = client.list_pull_request_work_item_ids(item.organizacao, item.projeto_azure, item.repositorio_id, item.pr_numero)
        except Exception:  # noqa: BLE001 — evidence just has nowhere to go; the review still runs
            work_items = []
        demand = submit_git_diff_review(item.projeto_slug, base_ref=item.branch_destino, head_ref=item.branch_origem)
        analyzed = (demand.analyzed_commit or item.commit_hash).lower()
        reference = {
            "system": "azure_devops", "origem": "polling", "repository_id": item.repositorio_id,
            "pull_request_id": item.pr_numero, "work_item_ids": work_items,
            "source_ref": item.branch_origem, "target_ref": item.branch_destino, "created_by": item.criador,
        }
        with get_repository_provider() as repos:
            repos.demands.set_external_reference(demand.id, reference, demand_key(item.repositorio_id, item.pr_numero, analyzed))
            repos.commit()
        demand_id = demand.id
    run_pipeline_for_demand(demand_id)
    with get_repository_provider() as repos:
        demand = repos.demands.get(demand_id)
        if demand is None or demand.status == str(DemandStatus.FAILED):
            repos.difsec.set_queue_state(fila_id, "falhou", "a revisão falhou (ver a demanda)", demand_id)
            repos.commit()
            raise RuntimeError(f"demanda {demand_id}: revisão falhou")
        repos.difsec.set_queue_state(fila_id, "concluida", None, demand_id)
        repos.commit()
    return "processada"


def _review_safely(fila_id: int) -> tuple[str, str | None]:
    try:
        return review_item(fila_id), None
    except Exception as exc:  # noqa: BLE001 — one PR failing never stops the batch
        logger.exception("polling: falha ao revisar o item %s da fila", fila_id)
        with get_repository_provider() as repos:
            item = next((i for i in repos.difsec.list_queue_items() if i.fila_id == fila_id), None)
            if item is not None and item.estado == "em_andamento":
                repos.difsec.set_queue_state(fila_id, "falhou", str(exc)[:2000])
            repos.commit()
        return "falha", str(exc)


def _process(result: CycleResult, now: datetime) -> None:
    with get_repository_provider() as repos:
        concorrencia = _int_config(repos, CONCORRENCIA_CONFIG_KEY, CONCORRENCIA_PADRAO)
        estabilidade = timedelta(minutes=_int_config(repos, ESTABILIDADE_CONFIG_KEY, ESTABILIDADE_PADRAO, minimo=0))
        candidates = []
        for item in repos.difsec.list_queue_items(("pendente", "falhou", "em_andamento")):
            if item.estado == "falhou" and item.tentativas >= MAX_TENTATIVAS:
                continue
            if item.estado == "em_andamento" and item.possuido_ate and item.possuido_ate >= now:
                continue  # someone is reviewing it right now
            if (item.push_em or item.criado_em) > now - estabilidade:
                result.aguardando += 1  # pushed less than MinutosEstabilidadeCommit ago
                continue
            candidates.append(item.fila_id)
        claimed = []
        for fila_id in candidates:
            if len(claimed) == concorrencia:
                result.aguardando += 1
                continue
            if repos.difsec.claim_queue_item(fila_id, now, now + LEASE, MAX_TENTATIVAS):
                claimed.append(fila_id)
        repos.commit()
    if not claimed:
        return
    with ThreadPoolExecutor(max_workers=concorrencia, thread_name_prefix="difsec-pr") as pool:
        for outcome, error in pool.map(_review_safely, claimed):
            if outcome == "processada":
                result.processadas += 1
            elif outcome == "ignorada":
                result.ignoradas += 1
            else:
                result.falhas += 1
                result.erros.append(error or "falha")


def _refresh_votes() -> None:
    """Suppression approval by a reviewer's vote, read on each cycle (no webhook)."""
    from psycortex.application import review_publication_service

    with get_repository_provider() as repos:
        demands = {i.demanda_id for i in repos.difsec.list_queue_items(("concluida",)) if i.demanda_id}
    for demand_id in sorted(demands):
        try:
            review_publication_service.refresh_suppression_votes(demand_id)
        except Exception:  # noqa: BLE001 — never stops the cycle
            logger.exception("polling: falha ao ler os votos da demanda %s", demand_id)


def run_cycle(now: datetime | None = None) -> CycleResult:
    now = now or _utcnow()
    with get_repository_provider() as repos:
        if not config_enabled(repos, ATIVO_CONFIG_KEY):
            return CycleResult(executado=False, motivo=f"ConfiguracaoReview.{ATIVO_CONFIG_KEY} desligado")
        if not repos.difsec.acquire_polling_lock(now, now + LEASE):
            return CycleResult(executado=False, motivo="outro ciclo ainda está em andamento")
        repos.commit()
        ciclo_id = repos.difsec.start_polling_cycle()
        repos.commit()
    result = CycleResult(executado=True, ciclo_id=ciclo_id)
    try:
        client = get_azure_devops_client()
        eligible, listed = _discover(client, result, now)
        _close_stale(client, eligible, listed, result)
        _process(result, now)
        _refresh_votes()
    except Exception as exc:  # noqa: BLE001 — recorded on the cycle; the next one starts clean
        logger.exception("polling: o ciclo %s falhou", ciclo_id)
        result.erros.append(f"ciclo: {exc}")
    finally:
        with get_repository_provider() as repos:
            repos.difsec.finish_polling_cycle(
                ciclo_id, encontradas=result.encontradas, elegiveis=result.elegiveis, processadas=result.processadas,
                ignoradas=result.ignoradas, falhas=result.falhas, aguardando=result.aguardando,
                detalhe="; ".join(result.erros)[:4000] or None,
            )
            repos.difsec.release_polling_lock()
            repos.commit()
    logger.info(
        "polling ciclo=%s: %s encontradas, %s elegíveis, %s processadas, %s ignoradas, %s com falha, %s aguardando",
        ciclo_id, result.encontradas, result.elegiveis, result.processadas, result.ignoradas, result.falhas, result.aguardando,
    )
    return result


def run_cycle_safely() -> CycleResult | None:
    try:
        return run_cycle()
    except Exception as exc:  # noqa: BLE001 — the polling thread must survive anything
        logger.exception("polling: falha ao iniciar o ciclo")
        record_system_warning("pr_polling_service.run_cycle", str(exc))
        return None


def interval_seconds() -> int:
    try:
        with get_repository_provider() as repos:
            return 60 * _int_config(repos, INTERVALO_CONFIG_KEY, INTERVALO_PADRAO)
    except Exception:  # noqa: BLE001 — unreadable configuration: the default
        return 60 * INTERVALO_PADRAO


def polling_loop(stop: threading.Event, cycle=run_cycle_safely, interval=interval_seconds,
                 initial_delay: float = ATRASO_INICIAL_SEGUNDOS) -> None:
    """One cycle, then wait IntervaloPollingMinutos, until `stop` is set. A cycle always finishes
    before the next one starts — no batch is ever started on top of one still running."""
    if stop.wait(initial_delay):
        return
    while not stop.is_set():
        cycle()
        if stop.wait(interval()):
            return


def start_polling_thread() -> tuple[threading.Thread, threading.Event]:
    stop = threading.Event()
    thread = threading.Thread(target=polling_loop, args=(stop,), name="difsec-pr-polling", daemon=True)
    thread.start()
    return thread, stop
