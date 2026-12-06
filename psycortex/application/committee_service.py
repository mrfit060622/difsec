"""The generalized Technical Committee (the source system's Technical Review Board, broadened
beyond code-only changes). Auto-convenes the specialists relevant to the demand's change type(s),
excludes anyone who acted as implementer on this same demand (self-review rule), collects one
individual verdict per committee member, and consolidates deterministically (worst verdict wins —
never another LLM call for consolidation, since that decision must be reproducible).
"""

from __future__ import annotations

from collections.abc import Callable

from psycortex.application.specialist_runner import ExecutionJob, execute_and_persist, execute_jobs_concurrently
from psycortex.application.specialist_selector import matches_keyword
from psycortex.domain.entities import CommitteeDecision, Demand, IndividualVerdict, SpecialistDefinition, SpecialistExecution
from psycortex.domain.enums import CommitteeVerdict, SpecialistRole, StageStatus
from psycortex.domain.ports import AIProvider, PipelineRepository
from psycortex.infrastructure.llm.json_extract import JsonExtractionError, extract_json
from psycortex.infrastructure.llm.prompt_builder import build_committee_prompt

# Secret-hardening / cost-safety pass (2026-08-26, before the first external-client run): a
# committee verdict is a single bounded object (status/findings/risks/recommendations/
# justification, no array that can grow), but each of those free-text fields can legitimately be
# a full paragraph — same truncated-JSON-loses-the-verdict risk audit_service._AUDIT_MAX_TOKENS
# was raised for. 8192, not audit's 16000: no growing findings array here, just a handful of
# text fields.
_COMMITTEE_MAX_TOKENS = 8192

# Worst-first: consolidation picks the first of these present among individual verdicts.
_SEVERITY_ORDER = [
    CommitteeVerdict.REPROVADO,
    CommitteeVerdict.NECESSITA_AJUSTES,
    CommitteeVerdict.APROVADO_COM_RECOMENDACOES,
    CommitteeVerdict.APROVADO,
    CommitteeVerdict.SEM_IMPACTO,
]


def determine_change_types(demand: Demand, change_type_config: dict[str, dict]) -> list[str]:
    """change_type_config: {change_type: {"keywords": [...], "specialists": [...]}}."""
    haystack = f"{demand.title}\n{demand.description}".lower()
    matched = [
        change_type
        for change_type, cfg in change_type_config.items()
        if any(matches_keyword(haystack, kw) for kw in cfg.get("keywords", []))
    ]
    if matched:
        return matched
    if "code_change" in change_type_config:
        return ["code_change"]
    if len(change_type_config) == 1:
        # A project with only one change_type defined (e.g. projects/legacy-app/'s
        # legacy_app_diagnosis) has no safe generic fallback the way "default" has "code_change" —
        # unconditionally picking that sole type would convene its full Committee roster for
        # every demand, including ones with no keyword relation to it at all. Returning no
        # change_type instead degrades safely: convene_roster([], ...) below produces an empty
        # roster, and committee_service._consolidate([]) already returns SEM_IMPACTO (never
        # blocks) for zero verdicts — the pipeline still completes normally, it just doesn't pay
        # for (or gate on) a committee review with no textual basis to be relevant. Deliberately
        # scoped to exactly this one-change-type shape — a project with several non-"code_change"
        # types keeps today's "fall back to the first one" behavior, unchanged, since that case
        # wasn't reported as a real problem.
        return []
    return list(change_type_config)[:1]


def convene_roster(
    change_types: list[str],
    change_type_config: dict[str, dict],
    all_specialists: list[SpecialistDefinition],
    implementer_specialist_ids: set[int],
) -> list[SpecialistDefinition]:
    """Union of specialists tied to the matched change types, excluding this demand's implementers
    (the ADR-0009 self-review rule, ported as a hard filter) and non-committee-eligible specialists.

    A specialist joins the roster via either of two equally-valid routes: the project's central
    `committee_convocation.yaml` lists their key under a matched change type, OR the specialist's
    own definition declares that change type in `always_include_in_committee_for` — letting a
    specialist package self-register for committees without editing the central config.

    A change_type config may set `ignore_self_review: true` (`git_diff_review`/`manual_diff_review`
    do today — see committee_convocation.yaml) to disable the implementer filter for this whole
    call, for every specialist in the roster — not just that change type's own specialist list.
    That flag exists because a git-diff/pasted-diff review has no real "implementer" the way a
    normal demand does — the code under review was written outside this pipeline entirely — so
    *any* specialist pulled onto the roster by matching the diff's raw content (e.g. database-
    engineer via "sql" appearing in the changed-files list) is in exactly the same boat as the
    always-guaranteed code-reviewer/security-engineer/chief-architect seats: none of them "wrote"
    this code, so none of them is self-reviewing. Real incident (demanda #25, 2026-10-07):
    database-engineer correctly flagged a real bug in round 1 (implementer) but was never a
    candidate for the committee round at all, because git_diff_review's fixed roster never
    included it — widening *that* roster (committee_convocation.yaml's `database_change`/
    `deploy_infra_change` entries) only works at all if matching the diff's content doesn't
    simultaneously disqualify the specialist for having "implemented" what it's reviewing. A
    demand matching a flagged change type (e.g. `git_diff_review`) alongside an unflagged one
    (e.g. `database_change`) exempts the whole roster, not just the flagged type's own names —
    narrowing the exemption per-change-type-instance would silently reintroduce this exact bug
    for every specialist pulled in by a *different*, unflagged, content-matched change type.
    """
    roster_keys: set[str] = set()
    for change_type in change_types:
        roster_keys.update(change_type_config.get(change_type, {}).get("specialists", []))
    for specialist in all_specialists:
        if set(specialist.always_include_in_committee_for) & set(change_types):
            roster_keys.add(specialist.key)

    self_review_exempt = any(change_type_config.get(ct, {}).get("ignore_self_review", False) for ct in change_types)

    by_key = {s.key: s for s in all_specialists}
    roster = [by_key[key] for key in roster_keys if key in by_key]
    return sorted(
        (s for s in roster if s.is_committee_eligible and (self_review_exempt or s.id not in implementer_specialist_ids)),
        key=lambda s: s.key,
    )


def _not_evaluated(specialist: SpecialistDefinition, reason: str) -> IndividualVerdict:
    return IndividualVerdict(
        specialist_id=specialist.id, specialist_key=specialist.key, status=CommitteeVerdict.NAO_AVALIADO,
        findings=f"Não avaliado. {reason}", risks="", recommendations="", justification="",
    )


def _verdict_from_execution(specialist: SpecialistDefinition, execution: SpecialistExecution) -> IndividualVerdict:
    """Parses the committee-response JSON schema out of an already-persisted execution.

    A member whose call failed (provider error, session limit, timeout), or whose answer carries
    no usable verdict (not valid JSON, no `status`, a `status` outside the five a specialist may
    give), is NAO_AVALIADO with the reason as the finding — never a judgment in either direction.
    It used to fall back to necessita_ajustes "so a failure never silently reads as approval";
    real incident (demanda #7, 2026-10-13) showed the other half of that: a failure then reads as
    a specialist having found problems, which is just as false. _consolidate is what keeps it from
    reading as approval now: one NAO_AVALIADO makes the whole round RODADA_INCOMPLETA."""
    if execution.status != StageStatus.COMPLETED:
        return _not_evaluated(specialist, f"A chamada deste membro do comitê falhou: {execution.error}")
    try:
        parsed = extract_json(execution.raw_output)
    except JsonExtractionError as exc:
        return _not_evaluated(specialist, f"Este membro do comitê não retornou um veredito estruturado: {exc}")
    try:
        status = CommitteeVerdict(parsed.get("status"))
    except ValueError:
        status = None
    if status is None or not status.is_judgment:
        return _not_evaluated(specialist, f"Este membro do comitê respondeu sem um status de veredito válido (status={parsed.get('status')!r}).")
    return IndividualVerdict(
        specialist_id=specialist.id,
        specialist_key=specialist.key,
        status=status,
        findings=parsed.get("findings", ""),
        risks=parsed.get("risks", ""),
        recommendations=parsed.get("recommendations", ""),
        justification=parsed.get("justification", ""),
        # Already extracted by execute_and_persist (ADR-0009) — reused here rather than
        # re-parsing raw_output a second time.
        confidence=execution.confidence,
    )


def _run_committee_member(
    ai_provider: AIProvider,
    pipeline_repo: PipelineRepository,
    pipeline_stage_id: int,
    specialist: SpecialistDefinition,
    demand: Demand,
    change_types: list[str],
    prior_analyses: list[tuple[str, str]],
    has_repository_context: bool,
    commit: Callable[[], None] | None = None,
    review_material: str = "",
) -> tuple[SpecialistExecution, IndividualVerdict]:
    system_prompt, user_message, cacheable_system_prefix = build_committee_prompt(
        specialist, demand, change_types, prior_analyses, has_repository_context, review_material
    )
    execution = execute_and_persist(
        ai_provider,
        pipeline_repo,
        specialist,
        SpecialistRole.ADVISOR,
        system_prompt,
        user_message,
        pipeline_stage_id=pipeline_stage_id,
        demand_id=demand.id,
        cacheable_system_prefix=cacheable_system_prefix,
        max_tokens=_COMMITTEE_MAX_TOKENS,
        commit=commit,
    )
    return execution, _verdict_from_execution(specialist, execution)


def _consolidate(verdicts: list[IndividualVerdict]) -> CommitteeVerdict:
    """Worst verdict present wins — among rounds every member actually judged. A round with even
    one NAO_AVALIADO member is RODADA_INCOMPLETA whatever the others said: the missing member may
    be exactly the one who would have blocked, so neither the approval nor the "worst so far" of
    the rest is this round's verdict."""
    present = {v.status for v in verdicts}
    if CommitteeVerdict.NAO_AVALIADO in present:
        return CommitteeVerdict.RODADA_INCOMPLETA
    return _worst(verdicts)


def _worst(verdicts: list[IndividualVerdict]) -> CommitteeVerdict:
    present = {v.status for v in verdicts}
    for severity in _SEVERITY_ORDER:
        if severity in present:
            return severity
    return CommitteeVerdict.SEM_IMPACTO


def _summary(verdicts: list[IndividualVerdict], consolidated: CommitteeVerdict) -> str:
    not_evaluated = [v.specialist_key for v in verdicts if v.status == CommitteeVerdict.NAO_AVALIADO]
    if not not_evaluated:
        return f"{len(verdicts)} especialista(s) avaliaram esta rodada; veredicto consolidado: {consolidated}."
    evaluated = [v for v in verdicts if v.status != CommitteeVerdict.NAO_AVALIADO]
    partial = f" Entre os que avaliaram, o parecer mais severo foi: {_worst(evaluated)}." if evaluated else ""
    return (
        f"Rodada incompleta: {len(not_evaluated)} de {len(verdicts)} especialista(s) não avaliaram "
        f"({', '.join(not_evaluated)}) porque a chamada falhou ou não retornou um veredito. Esta rodada não tem "
        f"veredito do comitê e não equivale a 'necessita_ajustes': use 'Refazer análise' para rodar a revisão de novo.{partial}"
    )


def convene(
    ai_provider: AIProvider,
    pipeline_repo: PipelineRepository,
    pipeline_run_id: int,
    pipeline_stage_id: int,
    demand: Demand,
    change_types: list[str],
    roster: list[SpecialistDefinition],
    round_number: int,
    prior_analyses: list[tuple[str, str]],
    has_repository_context: bool = True,
    max_workers: int = 2,
    commit: Callable[[], None] | None = None,
    review_material: str = "",
) -> CommitteeDecision:
    # Plano de Saneamento M10 (2026-10-10): every committee member's verdict is independent of
    # the others (none reads another's verdict) — same reasoning as the implementer round's own
    # concurrent path (pipeline_orchestrator._run_specialist_execution_stage). Only takes the
    # concurrent path when `commit` is actually given: execute_jobs_concurrently relies on it for
    # the up-front "every execution starts RUNNING" write, which has no meaning for the
    # commit=None / no-real-time-progress callers (tests mostly) that execute_and_persist itself
    # already supports — those keep the exact sequential behavior they always had.
    if commit is not None:
        jobs = []
        for specialist in roster:
            system_prompt, user_message, cacheable_system_prefix = build_committee_prompt(
                specialist, demand, change_types, prior_analyses, has_repository_context, review_material
            )
            jobs.append(
                ExecutionJob(
                    specialist=specialist,
                    role=SpecialistRole.ADVISOR,
                    system_prompt=system_prompt,
                    user_message=user_message,
                    cacheable_system_prefix=cacheable_system_prefix,
                    max_tokens=_COMMITTEE_MAX_TOKENS,
                )
            )
        executions = execute_jobs_concurrently(
            ai_provider, pipeline_repo, jobs,
            pipeline_stage_id=pipeline_stage_id, demand_id=demand.id, max_workers=max_workers, commit=commit,
        )
        verdicts = [_verdict_from_execution(specialist, execution) for specialist, execution in zip(roster, executions)]
    else:
        verdicts = []
        for specialist in roster:
            _execution, verdict = _run_committee_member(
                ai_provider, pipeline_repo, pipeline_stage_id, specialist, demand, change_types, prior_analyses, has_repository_context, commit=commit, review_material=review_material,
            )
            verdicts.append(verdict)

    consolidated = _consolidate(verdicts)
    blocking = {CommitteeVerdict.NECESSITA_AJUSTES, CommitteeVerdict.REPROVADO}
    approved_items = [v.findings for v in verdicts if v.status.is_judgment and v.status not in blocking and v.findings]
    rejected_items = [v.findings for v in verdicts if v.status in blocking and v.findings]
    risks = [v.risks for v in verdicts if v.risks]
    pending_items = [v.recommendations for v in verdicts if v.status in blocking and v.recommendations]
    recommendations = [v.recommendations for v in verdicts if v.recommendations]

    decision = CommitteeDecision(
        id=None,
        pipeline_run_id=pipeline_run_id,
        round_number=round_number,
        change_types=change_types,
        participating_specialist_ids=[s.id for s in roster],
        individual_verdicts=verdicts,
        consolidated_verdict=consolidated,
        summary=_summary(verdicts, consolidated),
        approved_items=approved_items,
        rejected_items=rejected_items,
        risks=risks,
        pending_items=pending_items,
        recommendations=recommendations,
    )
    return pipeline_repo.create_committee_decision(decision)
