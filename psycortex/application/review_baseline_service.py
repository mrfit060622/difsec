"""PLANO-DIFSEC E1 — the review baseline: one difsec.ExecucaoReview row per code review (plus one
difsec.ExecucaoAgente row per LLM call it made), recorded live at the end of every review and
backfilled from the history already in execucoes_especialistas/decisoes_comite, then summarized
into the numbers every later etapa is measured against (tokens per PR, duration, % blocked).

Everything here is derived from rows the pipeline already persists — recording never changes
what the pipeline does, and never fails a review (see record_review_execution_safely).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from statistics import mean

from psycortex.application.review_outcome_service import ai_finding_rows, refresh_recommendation
from psycortex.application.system_warning_service import record_system_warning
from psycortex.container import get_repository_provider
from psycortex.domain.difsec import AgentExecutionRecord, ReviewExecutionRecord
from psycortex.domain.entities import CommitteeDecision, Demand, PipelineStage, SpecialistExecution
from psycortex.domain.enums import CommitteeVerdict, DemandStatus, StageType

logger = logging.getLogger(__name__)

# The two change types projects/default/committee_convocation.yaml uses for a code review (a real
# git diff, or a pasted one) — the only demands that are reviews of a PR in the plan's sense.
REVIEW_CHANGE_TYPES = frozenset({"git_diff_review", "manual_diff_review"})

# difsec.ExecucaoReview.CommitHash is CHAR(40) NOT NULL; a pasted-diff review has no commit at all.
_NO_COMMIT = "0" * 40

# azure_devops_webhook_service's dedup key: "azure_devops:pr:{repository_id}:{pull_request_id}" —
# E6's polling adds "@{commit}" (one demand per reviewed commit, pr_polling_service.demand_key).
_PR_KEY_PATTERN = re.compile(r"^azure_devops:pr:[^:]+:(\d+)(?:@[0-9a-fA-F]+)?$")


def map_decision(verdict: CommitteeVerdict) -> str:
    """The committee's consolidated verdict in the plan's three-valued decision (Anexo B). An
    incomplete round (nobody judged it) counts as REPROVADA: today it stops the PR exactly like
    a verdict that found problems.

    E6: no longer what difsec.ExecucaoReview.Decisao records — that is the rules' technical
    recommendation (application/review_outcome_service.py); the AI never weighs in it."""
    if verdict.blocks_approval or not verdict.is_judgment:
        return "REPROVADA"
    if verdict == CommitteeVerdict.APROVADO_COM_RECOMENDACOES:
        return "APROVADA COM COMENTARIOS"
    return "APROVADA"


def stopped_for_human(verdict: CommitteeVerdict, demand: Demand) -> bool:
    """Whether today's pipeline held this PR for a human instead of completing it — the same
    condition as pipeline_orchestrator.run_demand_pipeline's NEEDS_HUMAN_REVIEW stop. This is
    what the plan calls a blocked PR ("qualquer achado bloqueia o merge")."""
    return verdict.has_recommendations or not verdict.is_judgment or bool(demand.external_reference)


def input_tokens(usage: dict) -> int:
    return int(usage.get("input_tokens", 0) or 0) + int(usage.get("cache_write_tokens", 0) or 0) + int(
        usage.get("cache_read_tokens", 0) or 0
    )


def pr_id_for(demand: Demand) -> str:
    match = _PR_KEY_PATTERN.match(demand.external_reference_key or "")
    if match:
        return match.group(1)
    work_items = (demand.external_reference or {}).get("work_item_ids") or []
    if work_items:
        return f"WI-{work_items[0]}"
    return f"demanda-{demand.id}"


def human_decision(demand: Demand, decision: CommitteeDecision) -> tuple[str | None, str | None, datetime | None]:
    """E6: the human's decision on the PR as PsyCortex holds it now — the approval or rejection
    recorded on the committee round (pipeline_repo.approve_committee_decision /
    reject_committee_decision) that still stands: a reopened demand is undecided again."""
    if demand.status == str(DemandStatus.COMPLETED) and decision.approved_by:
        return "APROVADA", decision.approved_by, decision.approved_at
    if demand.status == str(DemandStatus.REJECTED) and decision.rejected_by:
        return "REPROVADA", decision.rejected_by, decision.rejected_at
    return None, None, None


def _commit_hash(demand: Demand) -> str:
    commit = (demand.analyzed_commit or "").strip().lower()
    return commit if re.fullmatch(r"[0-9a-f]{40}", commit) else _NO_COMMIT


def _ms(start: datetime | None, end: datetime | None) -> int:
    if start is None or end is None:
        return 0
    return max(0, int((end - start).total_seconds() * 1000))


def _agent_records(executions: list[SpecialistExecution], stage_type_by_id: dict[int, str]) -> list[AgentExecutionRecord]:
    records = []
    for execution in sorted(executions, key=lambda e: (e.started_at or datetime.min, e.id or 0)):
        stage = stage_type_by_id.get(execution.pipeline_stage_id or -1, "")
        records.append(AgentExecutionRecord(
            agente=f"{execution.specialist_key_snapshot}@{stage}"[:100],
            modelo=(execution.model_used or "")[:100],
            tokens_entrada=input_tokens(execution.usage_json or {}),
            tokens_saida=int((execution.usage_json or {}).get("output_tokens", 0) or 0),
            duracao_ms=_ms(execution.started_at, execution.finished_at),
        ))
    return records


@dataclass
class _ReviewSource:
    demand: Demand
    decision: CommitteeDecision
    record: ReviewExecutionRecord


def _build_review_source(repos, demand_id: int) -> _ReviewSource | None:
    """None when this demand isn't a code review, or hasn't reached a committee decision yet
    (failed before it, or every implementer was blocked) — there's no review outcome to record."""
    demand = repos.demands.get(demand_id)
    if demand is None:
        return None
    run = repos.pipelines.get_run_by_demand(demand_id)
    if run is None:
        return None
    decisions = repos.pipelines.list_committee_decisions(run.id)
    if not decisions:
        return None
    decision = decisions[-1]
    if not REVIEW_CHANGE_TYPES.intersection(decision.change_types or []):
        return None

    stages: list[PipelineStage] = repos.pipelines.list_stages(run.id)
    committee_ends = [
        s.finished_at for s in stages
        if s.stage_type == StageType.COMMITTEE and s.round_number == decision.round_number and s.finished_at
    ]
    # Until the decision, not until the run finished: a run held for a human only finishes once
    # someone approves it, which can be days later and isn't review time.
    decided_at = committee_ends[-1] if committee_ends else (decision.created_at or run.finished_at)
    stage_type_by_id = {s.id: str(s.stage_type) for s in stages}
    decisao_humana, decidido_por, decidido_em = human_decision(demand, decision)

    record = ReviewExecutionRecord(
        demanda_id=demand.id,
        pr_id=pr_id_for(demand),
        commit_hash=_commit_hash(demand),
        decisao=map_decision(CommitteeVerdict(decision.consolidated_verdict)),
        duracao_ms=_ms(run.started_at, decided_at),
        iniciado_em=run.started_at,
        agentes=_agent_records(repos.pipelines.list_executions_for_run(run.id), stage_type_by_id),
        bloqueado=stopped_for_human(CommitteeVerdict(decision.consolidated_verdict), demand),
        decisao_humana=decisao_humana,
        decidido_por=(decidido_por or None) and decidido_por[:100],
        decidido_em=decidido_em.replace(tzinfo=None) if decidido_em else None,
    )
    return _ReviewSource(demand=demand, decision=decision, record=record)


def record_review_execution(demand_id: int) -> int | None:
    """Records (or re-records) this demand's review. Returns the ExecucaoId, or None when the
    demand isn't a decided code review. Called again after a human approves or rejects it, so the
    documentation/mentor calls made after the decision are counted too and the human decision is
    recorded next to the technical recommendation (E6)."""
    with get_repository_provider() as repos:
        source = _build_review_source(repos, demand_id)
        if source is None:
            return None
        execucao_id = repos.difsec.replace_review_execution(source.record)
        repos.catalog.replace_ai_findings(execucao_id, source.record.pr_id, ai_finding_rows(source.decision))
        refresh_recommendation(repos, execucao_id)
        return execucao_id


def record_review_execution_safely(demand_id: int, project_id: int | None = None) -> None:
    """The pipeline's hook: recording the baseline must never affect a review's outcome — same
    non-fatal contract as demand_service's other post-run hooks."""
    try:
        record_review_execution(demand_id)
    except Exception as exc:  # noqa: BLE001 — see docstring
        logger.exception("demand=%s: falha ao gravar difsec.ExecucaoReview (não afeta o review)", demand_id)
        record_system_warning(
            "review_baseline_service.record_review_execution", str(exc), project_id=project_id, demand_id=demand_id,
        )


def backfill_review_executions() -> list[int]:
    """Records every code review already in history. Idempotent — safe to re-run."""
    with get_repository_provider() as repos:
        demand_ids = sorted({d.id for p in repos.projects.list_all() for d in repos.demands.list_for_project(p.id)})
    recorded = []
    for demand_id in demand_ids:
        if record_review_execution(demand_id) is not None:
            recorded.append(demand_id)
    return recorded


@dataclass
class Baseline:
    reviews: int
    tokens_medios_por_pr: float
    tokens_entrada_medios_por_pr: float
    tokens_saida_medios_por_pr: float
    chamadas_medias_por_pr: float
    duracao_media_ms: float
    percentual_bloqueados: float
    por_decisao: dict[str, int]
    por_modelo: dict[str, int]
    primeiro_review: datetime | None
    ultimo_review: datetime | None
    demandas: list[int]


def compute_baseline() -> Baseline:
    """Over every recorded review except the ones a golden run created."""
    with get_repository_provider() as repos:
        golden_ids = repos.difsec.list_golden_review_execution_ids()
        records = [r for r in repos.difsec.list_review_executions() if r.execucao_id not in golden_ids]
        blocked = []
        for r in records:
            source = _build_review_source(repos, r.demanda_id) if r.demanda_id is not None else None
            blocked.append(bool(source and source.record.bloqueado))

    def avg(values: list[float]) -> float:
        return float(mean(values)) if values else 0.0

    por_decisao: dict[str, int] = {}
    por_modelo: dict[str, int] = {}
    for r in records:
        por_decisao[r.decisao] = por_decisao.get(r.decisao, 0) + 1
        for a in r.agentes:
            por_modelo[a.modelo] = por_modelo.get(a.modelo, 0) + 1
    started = [r.iniciado_em for r in records if r.iniciado_em]
    return Baseline(
        reviews=len(records),
        tokens_medios_por_pr=avg([sum(a.tokens_entrada + a.tokens_saida for a in r.agentes) for r in records]),
        tokens_entrada_medios_por_pr=avg([sum(a.tokens_entrada for a in r.agentes) for r in records]),
        tokens_saida_medios_por_pr=avg([sum(a.tokens_saida for a in r.agentes) for r in records]),
        chamadas_medias_por_pr=avg([len(r.agentes) for r in records]),
        duracao_media_ms=avg([r.duracao_ms for r in records]),
        percentual_bloqueados=(100.0 * sum(blocked) / len(blocked)) if blocked else 0.0,
        por_decisao=por_decisao,
        por_modelo=por_modelo,
        primeiro_review=min(started) if started else None,
        ultimo_review=max(started) if started else None,
        demandas=[r.demanda_id for r in records if r.demanda_id is not None],
    )
