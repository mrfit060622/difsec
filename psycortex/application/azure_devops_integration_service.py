"""Outbound counterpart to application/azure_devops_webhook_service.py (inbound): once a human
has approved or rejected a demand that came from the Azure DevOps PR webhook, posts the result
back — a work-item attachment with the full evidence (specialists' findings + the human's own
opinion, already rendered by application/documentation_service.py's committee-opinion document),
a PR comment summary, and — approval only — the approval vote on the PR.

Called only from application/demand_service.py's two non-fatal hooks
(_maybe_post_evidence_to_azure_devops / _maybe_post_rejection_to_azure_devops) and from its retry
(resend_decision_to_azure_devops): a failure in any one sub-step here must never affect the
demand's own already-decided outcome, and one sub-step failing (e.g. a deleted work item) must
never prevent the others from still running.

PLANO-DIFSEC E6 (tech lead, 2026-10-24) — the decision is human, its execution automatic:
- only a valid human decision recorded in PsyCortex is ever carried out here: the demand is in
  the decided status and the committee round carries who decided. Neither the AI's verdict nor the
  rules' findings authorize anything;
- carrying it out on Azure DevOps needs its own switch, ConfiguracaoReview.ExecutarDecisaoNoAzure
  (off by default) — separate from PublicarNoAzure, which only lets the analysis be published
  (application/review_publication_service.py);
- each sub-step is a difsec.AcaoAzure row keyed by demand, committee round and target: a double
  click, a retry or a redelivered request never repeats one that already happened, and a retry
  only redoes the ones that failed;
- before acting, the PR is read back: an abandoned PR, a PR completed with other code, or a PR
  that received commits after the analysis is a divergence — nothing is done on it and the reason
  is recorded, so the two platforms never silently disagree;
- the human approval is carried out as a vote 10 ("approved") of the PAT's identity on the PR —
  never a completion or a merge (tech lead, 2026-10-24): merging stays with the team on Azure
  DevOps, under the branch's own policies. AzureDevOpsRestClient.complete_pull_request is no
  longer called from anywhere.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from psycortex.application import evidence_report_service
from psycortex.container import get_azure_devops_client, get_repository_provider
from psycortex.domain.entities import CommitteeDecision, Demand, DocumentArtifact, Project
from psycortex.domain.enums import DemandStatus
from psycortex.infrastructure.vcs.azure_devops_url import parse_azure_devops_repo_url

logger = logging.getLogger(__name__)

EXECUTAR_DECISAO_CONFIG_KEY = "ExecutarDecisaoNoAzure"
# An em_andamento action older than this was abandoned (the process died mid-call): a retry may
# take it over.
_STALE_AFTER = timedelta(minutes=10)

# Azure Repos vote for "approved".
VOTO_APROVADO = 10

DESLIGADO = (
    "Não enviado ao Azure DevOps: a execução da decisão humana no Azure está desligada "
    f"(ConfiguracaoReview.{EXECUTAR_DECISAO_CONFIG_KEY}). A decisão vale no PsyCortex; reenvie depois de ligar."
)


def test_connection(project: Project) -> tuple[bool, str | None]:
    """Plano de Saneamento M4 (2026-10-10): lets a human find out the configured
    `AZURE_DEVOPS_PAT` is invalid *before* trusting it in a real approval — real incident
    (demandas #25/#26, 2026-10-08/09): the PAT was invalid, every evidence-posting attempt
    returned 401, and nobody knew until someone read the server log after the fact (see this
    module's own docstring: a failure here is by design non-fatal to the demand's outcome, which
    is exactly why it's also invisible without a dedicated check like this one). Never raises —
    this *is* the diagnostic path; any failure becomes `(False, <human-readable reason>)`."""
    parsed = parse_azure_devops_repo_url(project.github_repo or "")
    if parsed is None:
        return False, "github_repo não é uma URL do Azure DevOps reconhecível."
    organization, azure_project, _repo = parsed
    client = get_azure_devops_client()
    try:
        client.test_connection(organization, azure_project)
        return True, None
    except Exception as exc:  # noqa: BLE001 — this is the diagnostic path, never meant to raise further
        return False, str(exc)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def config_enabled(repos, chave: str) -> bool:
    """A ConfiguracaoReview switch. Missing (migration not applied yet) or unreadable counts as
    off: nothing reaches a real PR by accident."""
    try:
        valor = repos.catalog.get_config(chave)
    except Exception:  # noqa: BLE001 — see docstring
        logger.warning("ConfiguracaoReview.%s ilegível — tratado como desligado", chave)
        return False
    return (valor or "").strip().lower() in ("true", "1", "sim", "s")


def decision_execution_enabled() -> bool:
    with get_repository_provider() as repos:
        return config_enabled(repos, EXECUTAR_DECISAO_CONFIG_KEY)


@dataclass
class _HumanDecision:
    demand: Demand
    decision: CommitteeDecision
    pr_id: str


def _valid_human_decision(demand_id: int, aprovada: bool) -> tuple[_HumanDecision | None, str | None]:
    """The decision as PsyCortex holds it right now — re-read, never trusted from the caller:
    a demand reopened (or decided the other way) since then is no longer this decision."""
    from psycortex.application.review_baseline_service import pr_id_for

    with get_repository_provider() as repos:
        demand = repos.demands.get(demand_id)
        if demand is None:
            return None, "demanda não encontrada"
        run = repos.pipelines.get_run_by_demand(demand_id)
        decisions = repos.pipelines.list_committee_decisions(run.id) if run else []
    if not decisions:
        return None, "a demanda não tem rodada do comitê com decisão humana registrada"
    decision = decisions[-1]
    if aprovada and not (demand.status == str(DemandStatus.COMPLETED) and decision.approved_by):
        return None, f"não há aprovação humana válida (status atual: {demand.status})"
    if not aprovada and not (demand.status == str(DemandStatus.REJECTED) and decision.rejected_by):
        return None, f"não há reprovação humana válida (status atual: {demand.status})"
    return _HumanDecision(demand, decision, pr_id_for(demand)), None


class _Ledger:
    """difsec.AcaoAzure for one human decision."""

    def __init__(self, human: _HumanDecision, tipo_decisao: str):
        self._human = human
        self._prefixo = f"demanda:{human.demand.id}:rodada:{human.decision.id}:{tipo_decisao}"

    def key(self, acao: str) -> str:
        return f"{self._prefixo}:{acao}"

    def claim(self, acao: str, tipo: str) -> tuple[bool, str | None]:
        """(whether this caller does it now, why not when it doesn't)."""
        chave = self.key(acao)
        with get_repository_provider() as repos:
            taken = repos.difsec.claim_azure_action(
                chave, self._human.demand.id, self._human.pr_id, tipo, self._human.demand.analyzed_commit,
                _utcnow() - _STALE_AFTER,
            )
            repos.commit()
            if taken:
                return True, None
            current = repos.difsec.get_azure_action(chave)
        if current is None or current.estado == "concluida":
            return False, None
        if current.estado == "em_andamento":
            return False, f"{acao}: já está sendo executada por outra requisição"
        return False, f"{acao}: {current.detalhe or current.estado}"

    def finish(self, acao: str, estado: str, detalhe: str | None = None) -> None:
        with get_repository_provider() as repos:
            repos.difsec.finish_azure_action(self.key(acao), estado, detalhe)
            repos.commit()

    def block(self, acao: str, tipo: str, detalhe: str) -> None:
        """Records a divergence on an action without doing it."""
        if self.claim(acao, tipo)[0]:
            self.finish(acao, "bloqueada", detalhe)


def _run_step(ledger: _Ledger, acao: str, tipo: str, step, failures: list[str]) -> None:
    taken, reason = ledger.claim(acao, tipo)
    if not taken:
        if reason:
            failures.append(reason)
        return
    try:
        step()
    except Exception as exc:  # noqa: BLE001 — one sub-step failing must not block the others
        logger.exception("demanda=%s: falha em %s", ledger._human.demand.id, acao)
        ledger.finish(acao, "falhou", str(exc))
        failures.append(f"{acao}: {exc}")
        return
    ledger.finish(acao, "concluida")


def _marker(human: _HumanDecision, tipo_decisao: str) -> str:
    return f"<!-- difsec:{tipo_decisao} demanda={human.demand.id} rodada={human.decision.id} -->"


def _post_comment_once(client, target: tuple, marker: str, text: str) -> None:
    """Posts unless a comment with this marker is already on the PR — the ledger covers DifSec's
    own retries; this covers an answer that was lost after Azure DevOps had already saved it."""
    organization, azure_project, repository_id, pull_request_id = target
    for thread in client.list_pull_request_threads(organization, azure_project, repository_id, pull_request_id):
        if any(marker in (c.get("content") or "") for c in thread.get("comments") or []):
            return
    client.post_pull_request_comment(organization, azure_project, repository_id, pull_request_id, markdown_text=f"{text}\n\n{marker}")


def pull_request_divergence(pr: dict | None, analyzed_commit: str | None) -> str | None:
    """Why DifSec must not act on this PR for a decision about `analyzed_commit` — None when the
    PR is still what was analyzed (or already completed with exactly that code)."""
    if pr is None:
        return "o PR não foi encontrado no Azure DevOps"
    status = (pr.get("status") or "").lower()
    source = (pr.get("source_commit") or "").lower()
    analyzed = (analyzed_commit or "").lower()
    if status == "abandoned":
        return "o PR foi abandonado no Azure DevOps"
    if status == "completed" and source != analyzed:
        return f"o PR já foi concluído no Azure DevOps com outro commit ({source[:8]}), não o analisado ({analyzed[:8]})"
    if status == "active" and analyzed and source and source != analyzed:
        return (
            f"o PR recebeu commits depois da análise (analisado {analyzed[:8]}, atual {source[:8]}). "
            "Refaça a análise antes de decidir"
        )
    return None


def _build_evidence_file(project: Project, demand: Demand, document: DocumentArtifact) -> tuple[str, bytes]:
    """The readable HTML report (application/evidence_report_service.py) when it can be built;
    the raw committee-opinion markdown otherwise — a report that fails to render must never cost
    the work item its evidence."""
    try:
        report = evidence_report_service.build_evidence_report(project, demand)
    except Exception:  # noqa: BLE001 — see docstring
        logger.exception("demand=%s: falha ao montar o relatório HTML de evidência — anexando o markdown do parecer", demand.id)
        report = None
    if report is not None:
        return report
    return f"parecer-tecnico-demanda-{demand.id}.md", document.source_markdown.encode("utf-8")


def post_approval_evidence(project: Project, demand: Demand, document: DocumentArtifact) -> str | None:
    """Returns a combined, human-readable summary of every sub-step that failed or was not done
    (Plano de Saneamento M5, 2026-10-10) — None when every sub-step succeeded or had already been
    done. The caller (application/demand_service.py:_maybe_post_evidence_to_azure_devops)
    persists this on Demand.evidence_post_error; still never raises on a sub-step's own failure."""
    ref = demand.external_reference
    if not ref:
        return None
    parsed = parse_azure_devops_repo_url(project.github_repo or "")
    if parsed is None:
        error = "github_repo não é uma URL do Azure DevOps reconhecível — evidência não postada."
        logger.warning("demand=%s: %s", demand.id, error)
        return error
    if not decision_execution_enabled():
        return DESLIGADO
    human, invalid = _valid_human_decision(demand.id, aprovada=True)
    if human is None:
        return f"Nada foi feito no Azure DevOps: {invalid}."
    organization, azure_project, _repo = parsed
    client = get_azure_devops_client()
    ledger = _Ledger(human, "aprovacao")
    failures: list[str] = []

    repository_id = ref.get("repository_id")
    pull_request_id = ref.get("pull_request_id")
    has_pr = bool(repository_id and pull_request_id)
    pr = None
    if has_pr:
        try:
            pr = client.get_repository_pull_request(organization, azure_project, repository_id, pull_request_id)
        except Exception as exc:  # noqa: BLE001 — can't confirm the PR's state: act on nothing
            return f"Nada foi feito no Azure DevOps: não foi possível ler o PR ({exc})."
        divergence = pull_request_divergence(pr, human.demand.analyzed_commit)
        if divergence:
            ledger.block("voto_aprovacao", "voto_aprovacao", divergence)
            return f"Divergência com o Azure DevOps, nada foi feito: {divergence}."

    file_name, evidence_bytes = _build_evidence_file(project, demand, document)
    for work_item_id in ref.get("work_item_ids") or []:
        def _attach(work_item_id=work_item_id) -> None:
            attachment_url = client.upload_work_item_attachment(organization, azure_project, file_name, evidence_bytes)
            client.link_attachment_to_work_item(
                organization, azure_project, work_item_id, attachment_url,
                comment=f"Evidência do parecer técnico da demanda #{demand.id} (DifSec).",
            )
        _run_step(ledger, f"evidencia_work_item:{work_item_id}", "evidencia_work_item", _attach, failures)

    if not has_pr:
        return "; ".join(failures) or None

    target = (organization, azure_project, repository_id, pull_request_id)
    _run_step(ledger, "comentario_aprovacao", "comentario_aprovacao", lambda: _post_comment_once(
        client, target, _marker(human, "aprovacao"),
        f"**DifSec — demanda #{demand.id} aprovada por {human.decision.approved_by}.**\n\n{document.title}\n\n"
        "Evidência completa registrada no(s) work item(s) vinculado(s). O DifSec registra o voto de aprovação; "
        "a conclusão (merge) fica com a equipe, conforme as políticas da branch.",
    ), failures)

    if not human.demand.analyzed_commit:
        logger.warning("demand=%s: sem analyzed_commit — não é possível votar na PR com segurança", demand.id)
        failures.append("voto de aprovação: sem analyzed_commit registrado nesta demanda")
        return "; ".join(failures) or None

    def _vote() -> None:
        if (pr or {}).get("status", "").lower() == "completed":
            return  # already completed with the analyzed commit (pull_request_divergence checked it)
        # A PUT of the same vote: repeating it after a lost answer changes nothing.
        reviewer_id = client.get_authenticated_user_id(organization)
        client.vote_pull_request(organization, azure_project, repository_id, pull_request_id, reviewer_id, VOTO_APROVADO)
    _run_step(ledger, "voto_aprovacao", "voto_aprovacao", _vote, failures)

    return "; ".join(failures) or None


def post_rejection_notice(project: Project, demand: Demand, rejected_by: str, justification: str) -> str | None:
    """Never calls complete_pull_request — a reprovação must never conclude the PR, only record
    why on it. Returns what was not done (None when the notice is on the PR)."""
    ref = demand.external_reference
    if not ref:
        return None
    parsed = parse_azure_devops_repo_url(project.github_repo or "")
    if parsed is None:
        logger.warning("demand=%s: github_repo não é uma URL do Azure DevOps reconhecível — reprovação não postada", demand.id)
        return "github_repo não é uma URL do Azure DevOps reconhecível — reprovação não postada."
    organization, azure_project, _repo = parsed
    repository_id = ref.get("repository_id")
    pull_request_id = ref.get("pull_request_id")
    if not repository_id or not pull_request_id:
        return None
    if not decision_execution_enabled():
        return DESLIGADO
    human, invalid = _valid_human_decision(demand.id, aprovada=False)
    if human is None:
        return f"Nada foi feito no Azure DevOps: {invalid}."

    client = get_azure_devops_client()
    ledger = _Ledger(human, "reprovacao")
    failures: list[str] = []
    target = (organization, azure_project, repository_id, pull_request_id)
    _run_step(ledger, "comentario_reprovacao", "comentario_reprovacao", lambda: _post_comment_once(
        client, target, _marker(human, "reprovacao"),
        f"**DifSec — demanda #{demand.id} reprovada por {rejected_by}.**\n\n{justification}",
    ), failures)
    try:
        pr = client.get_repository_pull_request(organization, azure_project, repository_id, pull_request_id)
    except Exception:  # noqa: BLE001 — the notice is what matters here; the check is extra
        pr = None
    if pr is not None and (pr.get("status") or "").lower() == "completed":
        failures.append(
            "Divergência: o PR já está concluído no Azure DevOps — a reprovação ficou registrada no PsyCortex e no PR, "
            "mas o merge não é desfeito pelo DifSec"
        )
    return "; ".join(failures) or None
