"""Drives one Demand through the full stage sequence: intake -> routing -> specialist_execution
-> committee -> documentation -> knowledge_registration -> mentor -> completion, writing a
PipelineStage row at every step (the traceability backbone the dashboard and trace API read).

Each stage is its own function and commits as soon as it finishes (via `deps.commit()`) — a
demand's progress becomes durable and visible to other DB connections (the dashboard, a
concurrent demand's pipeline run) one stage at a time, rather than only after the entire
multi-LLM-call run finishes. See docs/decisions/0001-per-stage-commit-for-pipeline-runs.md for
why this replaced the original single-transaction-per-run design.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from psycortex.application import (
    committee_service,
    documentation_service,
    evolution_service,
    knowledge_graph_service,
    knowledge_service,
    mentor_service,
    triage_service,
)
from psycortex.application.code_access_log_service import log_code_access
from psycortex.application.specialist_runner import ExecutionJob, execute_jobs_concurrently
from psycortex.infrastructure.llm.prompt_builder import build_specialist_prompt
from psycortex.application.specialist_selector import select_specialists
from psycortex.config import get_settings
from psycortex.domain.config import ProjectRuntimeConfig
from psycortex.domain.entities import (
    CommitteeDecision,
    Demand,
    PipelineRun,
    PipelineStage,
    PlaybookSnapshot,
    SpecialistDefinition,
    SpecialistExecution,
)
from psycortex.domain.enums import CodeAccessSource, DemandStatus, SpecialistRole, StageStatus, StageType
from psycortex.domain.ports import (
    AIProvider,
    ContextEngine,
    DocgenPort,
    DocumentRepository,
    GraphMemoryPort,
    KnowledgeRepository,
    MentorRepository,
    PipelineRepository,
    PlaybookSnapshotRepository,
)
from psycortex.infrastructure.docgen.engine import render_graph_mermaid

logger = logging.getLogger(__name__)

_DEFAULT_MENTOR = SpecialistDefinition(
    id=None,
    project_id=0,
    key="technical-mentor",
    role="Technical Mentor",
    system_prompt_body=(
        "You never implement, never review, and never reopen a settled decision. You observe a "
        "completed delivery and produce exactly one prioritized learning topic for the team."
    ),
)


def _find_mentor(specialists: list[SpecialistDefinition]) -> SpecialistDefinition:
    return next((s for s in specialists if s.key == "technical-mentor"), _DEFAULT_MENTOR)


@dataclass
class PipelineDependencies:
    """Bundles everything the orchestrator needs beyond the AIProvider/pipeline_repo pair, so
    adding a stage (documentation, knowledge, mentor) doesn't keep growing the function signature.

    `commit` makes each stage's persistence durable independently of the others — it's a bound
    `Session.commit` from whatever session the repos below share, injected here so this module
    never imports sqlalchemy directly (see domain/ports.py's module docstring for why that seam
    matters).
    """

    ai_provider: AIProvider
    pipeline_repo: PipelineRepository
    document_repo: DocumentRepository
    knowledge_repo: KnowledgeRepository
    mentor_repo: MentorRepository
    playbook_snapshot_repo: PlaybookSnapshotRepository
    graph_memory: GraphMemoryPort
    docgen_engine: DocgenPort
    context_engine: ContextEngine
    commit: Callable[[], None]
    projects_root: Path
    project_slug: str
    project_id: int
    docs_output_dir: Path
    repository_path: str | None = None
    # application/review_material_service.py — "" for anything but a git-diff review.
    review_material: str = ""
    # Plano de Saneamento M10 (2026-10-10) — see domain/entities.py:Project.specialist_concurrency
    # and application/specialist_runner.py:execute_jobs_concurrently. Default 2 here matches the
    # entity's own default, so any caller that predates this field (tests mostly) keeps behaving
    # like a conservative, bounded-but-real concurrency instead of reverting to fully sequential.
    specialist_concurrency: int = 2


def _feedback_guidance(base_guidance: str, rejected_items: list[str], pending_items: list[str]) -> str:
    if not (rejected_items or pending_items):
        return base_guidance
    feedback = "The Technical Committee requested changes in the previous round:\n" + "\n".join(
        f"- {item}" for item in [*rejected_items, *pending_items]
    )
    return f"{base_guidance}\n\n{feedback}" if base_guidance else feedback


# Mirrors committee_convocation.yaml's `git_diff_review` keyword and
# code_review_service._PASTED_DIFF_TRIGGER_PHRASE — duplicated as local constants rather than
# importing a private name across modules (same house convention as code_review_service.py's own
# _MAX_PASTED_DIFF_CHARS, which mirrors git_diff_reader._MAX_DIFF_CHARS the same way). Both
# phrases are deliberately specific fixed strings a free-text demand could never accidentally
# contain — see their own definitions for why.
_DIFF_ALREADY_EMBEDDED_MARKERS = ("revisão de código via git diff", "revisão de código via diff colado manualmente")

# Mirrors specialist_runner._SPECIALIST_MAX_TOKENS — duplicated as a local constant rather than
# importing a private name across modules (same house convention as above).
_SPECIALIST_MAX_TOKENS = 8192


def _demand_already_has_diff(demand: Demand) -> bool:
    """User-reported problem (2026-10-07): a git-diff-review demand's prompt was *also* getting a
    full Context Engine repository scan (top-level directories, detected languages, README
    excerpt, recent commits) bolted on top of the diff that is already the demand's complete,
    resolved subject matter — noise that dilutes focus on the actual change under review (and,
    for a project with an unfinished generic README, actively misleading noise) and was perceived
    as "comparing the whole codebase" rather than reviewing just the change. A demand whose
    description already carries a resolved diff (git-diff or pasted) has no need for a *separate*
    general codebase overview; an ordinary free-text demand still gets one, same as always."""
    text = (demand.description or "").lower()
    return any(marker in text for marker in _DIFF_ALREADY_EMBEDDED_MARKERS)


def _all_implementers_blocked(executions: list[SpecialistExecution]) -> bool:
    """True only when every implementer that actually completed self-reported `blocked=True`
    (SpecialistExecution.blocked — see its own docstring). Empty on purpose for the two cases that
    must never trigger this: no executions at all (nothing was routed — unrelated situation), and
    every execution FAILED rather than completed (a provider outage, not "nothing to implement" —
    already handled by the Committee's own existing FAILED-execution degradation)."""
    completed = [e for e in executions if e.status == StageStatus.COMPLETED]
    return bool(completed) and all(e.blocked for e in completed)


def _run_intake_stage(deps: PipelineDependencies, run: PipelineRun, demand: Demand) -> None:
    stage = deps.pipeline_repo.create_stage(PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.INTAKE, status=StageStatus.RUNNING))
    deps.commit()
    deps.pipeline_repo.finish_stage(stage.id, StageStatus.COMPLETED, {"demand_id": demand.id})
    deps.commit()


def _run_routing_stage(
    deps: PipelineDependencies, run: PipelineRun, demand: Demand, specialists: list[SpecialistDefinition], config: ProjectRuntimeConfig
) -> list[SpecialistDefinition]:
    stage = deps.pipeline_repo.create_stage(PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.ROUTING, status=StageStatus.RUNNING))
    deps.commit()
    selected = select_specialists(demand, specialists, fallback_key=config.fallback_specialist_key)
    deps.pipeline_repo.finish_stage(stage.id, StageStatus.COMPLETED, {"selected_specialist_keys": [s.key for s in selected]})
    deps.commit()
    logger.info("demand=%s routing selected specialists=%s", demand.id, [s.key for s in selected])
    return selected


def _run_specialist_execution_stage(
    deps: PipelineDependencies,
    run: PipelineRun,
    demand: Demand,
    selected: list[SpecialistDefinition],
    config: ProjectRuntimeConfig,
    round_number: int,
    rejected_items: list[str],
    pending_items: list[str],
) -> list[SpecialistExecution]:
    stage = deps.pipeline_repo.create_stage(
        PipelineStage(
            id=None, pipeline_run_id=run.id, stage_type=StageType.SPECIALIST_EXECUTION, round_number=round_number, status=StageStatus.RUNNING
        )
    )
    deps.commit()

    # Computed once per round (not once per specialist) — every specialist in the same round sees
    # the same snapshot of the repository. A missing/unset repository_path degrades to no context,
    # never an error (Módulo 07: context is enrichment, not a hard requirement). Skipped entirely
    # when the demand already carries a resolved diff (git-diff/pasted review) — see
    # _demand_already_has_diff's own docstring for why a second, general repository scan on top
    # of an already-focused diff is noise, not help.
    project_context = ""
    context_output: dict = {"repository_path": deps.repository_path}
    context_file_count = 0
    if deps.repository_path and _demand_already_has_diff(demand):
        # Truthful skip note, not an empty string: an empty project_context would make
        # build_specialist_prompt fall into its "no repository context at all, you may be
        # blocked" framing — wrong here, since the diff embedded in the demand's own text below
        # *is* real, already-resolved repository content, just not a second general scan on top
        # of it.
        project_context = (
            "Contexto geral do repositório não gerado para esta demanda de propósito: o diff "
            "completo já está no texto da demanda abaixo, e é o escopo inteiro e focado desta "
            "análise — não uma amostra mais ampla do código."
        )
        context_output["skipped_general_scan_diff_already_embedded"] = True
    elif deps.repository_path:
        context = deps.context_engine.build_context(Path(deps.repository_path))
        project_context = context.summary
        context_output.update(
            detected_languages=context.detected_languages, file_count_scanned=context.file_count_scanned, truncated=context.truncated
        )
        context_file_count = context.file_count_scanned

    jobs = []
    for specialist in selected:
        base_guidance = config.playbook_guidance_by_key.get(specialist.key, "")
        guidance = _feedback_guidance(base_guidance, rejected_items, pending_items) if round_number > 1 else base_guidance
        # ADR-0009 (Auditor): snapshot hashed from base_guidance only, not the feedback-augmented
        # `guidance` — committee feedback varies every round and isn't part of "which playbook
        # version" a specialist followed, only the playbook/skill content itself is.
        playbook_snapshot_hash = None
        if base_guidance:
            snapshot = deps.playbook_snapshot_repo.get_or_create(
                PlaybookSnapshot(
                    id=None,
                    project_id=deps.project_id,
                    content_hash=hashlib.sha256(base_guidance.encode("utf-8")).hexdigest(),
                    specialist_key=specialist.key,
                    playbook_ids=config.playbook_ids_by_key.get(specialist.key, []),
                    guidance_text=base_guidance,
                )
            )
            playbook_snapshot_hash = snapshot.content_hash
        system_prompt, user_message, cacheable_system_prefix = build_specialist_prompt(
            specialist, demand, guidance, project_context, deps.review_material,
        )
        jobs.append(
            ExecutionJob(
                specialist=specialist,
                role=SpecialistRole.IMPLEMENTER,
                system_prompt=system_prompt,
                user_message=user_message,
                playbook_snapshot_hash=playbook_snapshot_hash,
                cacheable_system_prefix=cacheable_system_prefix,
                max_tokens=_SPECIALIST_MAX_TOKENS,
            )
        )
    # Plano de Saneamento M10 (2026-10-10): every implementer in this round is independent of the
    # others (none reads another's output) — see execute_jobs_concurrently's own docstring for why
    # only the AIProvider calls themselves run off the main thread, bounded by
    # Project.specialist_concurrency, never "however many were selected".
    executions = execute_jobs_concurrently(
        deps.ai_provider, deps.pipeline_repo, jobs,
        pipeline_stage_id=stage.id, demand_id=demand.id, max_workers=deps.specialist_concurrency, commit=deps.commit,
    )
    all_blocked = _all_implementers_blocked(executions)
    deps.pipeline_repo.finish_stage(
        stage.id,
        StageStatus.COMPLETED,
        {
            "execution_ids": [e.id for e in executions],
            "project_context": context_output,
            "all_implementers_blocked": all_blocked,
            "blocked_reasons": [e.blocked_reason for e in executions if e.blocked and e.blocked_reason],
        },
    )
    deps.commit()
    if deps.repository_path and not _demand_already_has_diff(demand):
        # Logged only after the stage's own commit above — same timing this codebase's other
        # nested-session best-effort hooks already rely on (evolution_service.
        # analyze_committee_patterns, called right after _run_committee_stage's own deps.commit()):
        # log_code_access opens its own independent session, and doing that while the outer
        # session here still has an open write in flight deadlocks SQLite ("database is locked").
        log_code_access(deps.project_id, CodeAccessSource.CONTEXT_ENGINE, deps.repository_path, context_file_count, demand_id=demand.id)
    return executions


def _run_committee_stage(
    deps: PipelineDependencies,
    run: PipelineRun,
    demand: Demand,
    specialists: list[SpecialistDefinition],
    executions: list[SpecialistExecution],
    config: ProjectRuntimeConfig,
    round_number: int,
) -> CommitteeDecision:
    stage = deps.pipeline_repo.create_stage(
        PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.COMMITTEE, round_number=round_number, status=StageStatus.RUNNING)
    )
    deps.commit()
    implementer_ids = {e.specialist_id for e in executions}
    prior_analyses = [(e.specialist_key_snapshot, e.raw_output) for e in executions]

    change_types = committee_service.determine_change_types(demand, config.change_type_config)
    roster = committee_service.convene_roster(change_types, config.change_type_config, specialists, implementer_ids)
    if get_settings().committee_selective_triage_enabled:
        # AI cost-orchestration Etapa D (ADR-0020): narrows `roster` before the (often
        # premium-tier) reviewers actually run. Attached to this same committee stage.id — never a
        # separate StageType, since triage is part of running the round, not its own phase.
        roster = triage_service.select_triaged_roster(deps.ai_provider, deps.pipeline_repo, stage.id, demand, change_types, roster)
    decision = committee_service.convene(
        deps.ai_provider, deps.pipeline_repo, run.id, stage.id, demand, change_types, roster, round_number, prior_analyses,
        has_repository_context=bool(deps.repository_path), max_workers=deps.specialist_concurrency, commit=deps.commit,
        review_material=deps.review_material,
    )
    deps.pipeline_repo.finish_stage(stage.id, StageStatus.COMPLETED, {"consolidated_verdict": str(decision.consolidated_verdict), "round": round_number})
    deps.commit()
    logger.info("demand=%s committee round=%s verdict=%s", demand.id, round_number, decision.consolidated_verdict)

    # Módulo 15 (Inteligência Evolutiva): pure SQL pattern-detection over already-persisted
    # verdicts, no LLM call — cheap enough to run inline. Best-effort by design, same non-fatal
    # contract as ContextEngine.build_context/RepositorySource.fetch_local_path: a bug here must
    # never break demand processing.
    try:
        evolution_service.analyze_committee_patterns(demand.project_id)
    except Exception:
        logger.exception("demand=%s evolution pattern analysis failed (non-fatal)", demand.id)

    return decision


def _run_documentation_stage(
    deps: PipelineDependencies, run: PipelineRun, demand: Demand, decision: CommitteeDecision, executions: list[SpecialistExecution]
) -> None:
    stage = deps.pipeline_repo.create_stage(
        PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.DOCUMENTATION, status=StageStatus.RUNNING)
    )
    deps.commit()
    try:
        # Resolves each execution's playbook_snapshot_hash (ADR-0009) to human-readable playbook
        # ids, so a template can cite "which known-pattern playbook this diagnosis matched" —
        # kept here (not in documentation_service.py) since it's a repository lookup, and
        # documentation_service stays a pure render+persist step with no repo dependencies.
        playbook_names_by_specialist_key: dict[str, list[str]] = {}
        for execution in executions:
            if not execution.playbook_snapshot_hash:
                continue
            snapshot = deps.playbook_snapshot_repo.get_by_hash(deps.project_id, execution.playbook_snapshot_hash)
            if snapshot and snapshot.playbook_ids:
                playbook_names_by_specialist_key[execution.specialist_key_snapshot] = snapshot.playbook_ids

        document = documentation_service.generate_committee_opinion_document(
            deps.docgen_engine, deps.document_repo, deps.project_slug, deps.project_id, demand, decision, deps.docs_output_dir,
            playbook_names_by_specialist_key=playbook_names_by_specialist_key,
        )
        deps.pipeline_repo.finish_stage(stage.id, StageStatus.COMPLETED, {"document_id": document.id})
    except Exception as exc:  # noqa: BLE001 — documentation failures must not block completion
        logger.warning("demand=%s documentation stage failed: %s", demand.id, exc)
        deps.pipeline_repo.finish_stage(stage.id, StageStatus.FAILED, {}, error=str(exc))
    deps.commit()


def _run_knowledge_stage(deps: PipelineDependencies, run: PipelineRun, demand: Demand, executions: list[SpecialistExecution]) -> None:
    stage = deps.pipeline_repo.create_stage(
        PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.KNOWLEDGE_REGISTRATION, status=StageStatus.RUNNING)
    )
    deps.commit()
    output: dict = {}
    try:
        components, decisions = knowledge_service.register_knowledge_from_executions(deps.knowledge_repo, deps.project_id, demand, executions)
        output["component_count"] = len(components)
        output["decision_count"] = len(decisions)

        # Módulo 08 — Knowledge Graph: same data, fed into Graphiti as episodes for extraction.
        semantic_episode = knowledge_graph_service.register_semantic_episode_from_knowledge(
            deps.graph_memory, deps.project_id, demand, components, decisions
        )
        if semantic_episode:
            output["semantic_episode_uuid"] = semantic_episode.episode_uuid
            output["semantic_entities_extracted"] = semantic_episode.entities_extracted
            output["semantic_edges_extracted"] = semantic_episode.edges_extracted
        if deps.repository_path:
            structural_episode = knowledge_graph_service.register_structural_episode(deps.graph_memory, deps.project_id, deps.repository_path)
            if structural_episode:
                output["structural_episode_uuid"] = structural_episode.episode_uuid
                output["structural_entities_extracted"] = structural_episode.entities_extracted
                output["structural_edges_extracted"] = structural_episode.edges_extracted

        deps.pipeline_repo.finish_stage(stage.id, StageStatus.COMPLETED, output)
    except Exception as exc:  # noqa: BLE001 — knowledge extraction failures must not block completion
        logger.warning("demand=%s knowledge_registration stage failed: %s", demand.id, exc)
        deps.pipeline_repo.finish_stage(stage.id, StageStatus.FAILED, output, error=str(exc))
    deps.commit()


def _run_mentor_stage(
    deps: PipelineDependencies,
    run: PipelineRun,
    demand: Demand,
    specialists: list[SpecialistDefinition],
    executions: list[SpecialistExecution],
    decision: CommitteeDecision,
) -> None:
    stage = deps.pipeline_repo.create_stage(PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.MENTOR, status=StageStatus.RUNNING))
    deps.commit()
    try:
        mentor_specialist = _find_mentor(specialists)
        learning_entry, episode_result, study_markdown = mentor_service.run_mentor_stage(
            deps.ai_provider,
            deps.pipeline_repo,
            stage.id,
            deps.mentor_repo,
            deps.graph_memory,
            render_graph_mermaid,
            mentor_specialist,
            deps.project_id,
            demand,
            executions,
            decision.summary,
        )
        # The study document is a secondary artifact of the mentor stage — a template/rendering
        # failure here must not erase the fact that the mandatory learning entry was produced.
        doc_error = None
        try:
            documentation_service.generate_daily_study_document(
                deps.docgen_engine,
                deps.document_repo,
                deps.project_slug,
                deps.project_id,
                demand,
                learning_entry.theme,
                learning_entry.level,
                str(learning_entry.selection_criterion),
                study_markdown,
                deps.docs_output_dir,
            )
        except Exception as doc_exc:  # noqa: BLE001
            logger.warning("demand=%s mentor study document rendering failed: %s", demand.id, doc_exc)
            doc_error = str(doc_exc)
        output = {"theme": learning_entry.theme}
        if episode_result:
            output["episode_uuid"] = episode_result.episode_uuid
            output["entities_extracted"] = episode_result.entities_extracted
            output["edges_extracted"] = episode_result.edges_extracted
        deps.pipeline_repo.finish_stage(stage.id, StageStatus.COMPLETED, output, error=doc_error)
    except Exception as exc:  # noqa: BLE001 — the mentor stage must never block a demand from completing
        logger.warning("demand=%s mentor stage failed: %s", demand.id, exc)
        deps.pipeline_repo.finish_stage(stage.id, StageStatus.FAILED, {}, error=str(exc))
    deps.commit()


def _run_completion_stage(deps: PipelineDependencies, run: PipelineRun) -> None:
    """Real gap (2026-09-25): StageType.COMPLETION has existed in the enum (and in the frontend's
    fixed STAGE_ORDER) since the esteira was built, but no code path ever created a PipelineStage
    for it — every demand's "Conclusão" dot showed pending forever, for every demand, regardless
    of outcome, since finish_run() only updates PipelineRun.status, never a stage row. This is the
    pipeline's own final, always-instantaneous stage (mirroring _run_intake_stage's shape) — it
    marks that the pipeline itself finished running, independent of whether the demand's outcome
    was an approval or a rejection; a rejected demand still reaches this exactly like a completed
    one, since the pipeline correctly did its job either way. Called right before every terminal
    finish_run() (COMPLETED or REJECTED) — never for NEEDS_HUMAN_REVIEW, which isn't terminal."""
    stage = deps.pipeline_repo.create_stage(PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.COMPLETION, status=StageStatus.RUNNING))
    deps.commit()
    deps.pipeline_repo.finish_stage(stage.id, StageStatus.COMPLETED, {})
    deps.commit()


def run_demand_pipeline(
    deps: PipelineDependencies,
    demand: Demand,
    specialists: list[SpecialistDefinition],
    config: ProjectRuntimeConfig,
) -> PipelineRun:
    """Runs exactly one committee round, then either completes automatically (verdict has no
    recommendations at all: sem_impacto/aprovado) or stops for a human decision (any verdict with
    recommendations — aprovado_com_recomendacoes, necessita_ajustes, reprovado). See
    docs/decisions/0026-pause-approve-reject-committee-recommendations.md: this replaces the
    previous automatic multi-round retry loop (up to `config.committee_round_cap`) — a human now
    always decides how to act on a recommendation (pausar to go apply it, aprovar, or reprovar)
    instead of the pipeline silently re-reviewing itself.
    """
    run = deps.pipeline_repo.create_run(PipelineRun(id=None, demand_id=demand.id))
    deps.commit()

    _run_intake_stage(deps, run, demand)
    selected = _run_routing_stage(deps, run, demand, specialists, config)

    executions = _run_specialist_execution_stage(deps, run, demand, selected, config, round_number=1, rejected_items=[], pending_items=[])
    if _all_implementers_blocked(executions):
        # Nothing for the Committee to review: convening it here would only produce a content-free
        # unanimous "sem_impacto" (see committee_service's own docstring on that verdict), which
        # has no recommendations and would auto-complete a demand that never actually got any real
        # work done. Skip straight to a distinct terminal state instead — see
        # domain/enums.py:DemandStatus.NEEDS_MORE_INFO for why this must never read as COMPLETED.
        deps.pipeline_repo.finish_run(run.id, str(DemandStatus.NEEDS_MORE_INFO))
        deps.commit()
        logger.info("demand=%s all implementers reported blocked — awaiting more information, no Committee convened", demand.id)
        return run

    decision = _run_committee_stage(deps, run, demand, specialists, executions, config, round_number=1)

    # demand.external_reference (set only for a demand created from an inbound webhook — today,
    # application/azure_devops_webhook_service.py's Azure DevOps PR integration) forces this stop
    # unconditionally, regardless of verdict: a PR must never auto-complete — and therefore never
    # auto-trigger application/azure_devops_integration_service.py's evidence-posting +
    # PR-completion hook — without an explicit human approval on record, even when the Committee's
    # own verdict is a perfectly clean aprovado/sem_impacto with zero recommendations.
    # An incomplete round (a member's call failed — see CommitteeVerdict.RODADA_INCOMPLETA) stops
    # here too: it has no verdict, so it must never fall through to the automatic completion below
    # the way a clean aprovado does.
    if (
        decision.consolidated_verdict.has_recommendations
        or not decision.consolidated_verdict.is_judgment
        or bool(demand.external_reference)
    ):
        deps.pipeline_repo.finish_run(run.id, str(DemandStatus.NEEDS_HUMAN_REVIEW))
        deps.commit()
        logger.info(
            "demand=%s verdict=%s external_reference=%s — awaiting human decision",
            demand.id, decision.consolidated_verdict, bool(demand.external_reference),
        )
        return run

    _run_documentation_stage(deps, run, demand, decision, executions)
    _run_knowledge_stage(deps, run, demand, executions)
    _run_mentor_stage(deps, run, demand, specialists, executions, decision)
    _run_completion_stage(deps, run)

    deps.pipeline_repo.finish_run(run.id, str(DemandStatus.COMPLETED))
    deps.commit()
    return run


def resume_after_human_approval(
    deps: PipelineDependencies,
    demand: Demand,
    specialists: list[SpecialistDefinition],
    approved_by: str,
    justification: str,
) -> PipelineRun:
    """The "aprovar" action for a demand in DemandStatus.NEEDS_HUMAN_REVIEW (see
    run_demand_pipeline: any committee verdict with recommendations stops there instead of
    completing automatically): records the approval on the committee round that caused the stop,
    then runs exactly the three stages that were skipped — documentation -> knowledge_registration
    -> mentor — using that same round's specialist executions, precisely as if the committee had
    produced a verdict with no recommendations. See
    docs/decisions/0023-human-approval-override-for-needs-human-review.md and
    docs/decisions/0026-pause-approve-reject-committee-recommendations.md.
    """
    run = deps.pipeline_repo.get_run_by_demand(demand.id)
    if run is None or run.status != str(DemandStatus.NEEDS_HUMAN_REVIEW):
        raise ValueError(
            f"demand={demand.id} is not awaiting human review "
            f"(run status: {run.status if run else 'no pipeline run'})"
        )

    decisions = deps.pipeline_repo.list_committee_decisions(run.id)
    if not decisions:
        raise ValueError(f"demand={demand.id} has no committee decision to approve")
    decision = decisions[-1]

    execution_stages = [s for s in deps.pipeline_repo.list_stages(run.id) if s.stage_type == StageType.SPECIALIST_EXECUTION]
    if not execution_stages:
        raise ValueError(f"demand={demand.id} has no specialist_execution stage to resume from")
    last_stage = max(execution_stages, key=lambda s: s.round_number)
    executions = deps.pipeline_repo.list_executions(last_stage.id)

    deps.pipeline_repo.approve_committee_decision(decision.id, approved_by, justification)
    deps.commit()
    logger.info("demand=%s round=%s human-approved by=%r — resuming pipeline", demand.id, decision.round_number, approved_by)

    _run_documentation_stage(deps, run, demand, decision, executions)
    _run_knowledge_stage(deps, run, demand, executions)
    _run_mentor_stage(deps, run, demand, specialists, executions, decision)
    _run_completion_stage(deps, run)

    deps.pipeline_repo.finish_run(run.id, str(DemandStatus.COMPLETED))
    deps.commit()
    return run


def reject_after_human_review(
    deps: PipelineDependencies,
    demand: Demand,
    rejected_by: str,
    justification: str,
) -> PipelineRun:
    """The "reprovar" action for a demand in DemandStatus.NEEDS_HUMAN_REVIEW — the counterpart to
    resume_after_human_approval above. Unlike approval, this never runs knowledge_registration or
    mentor: there is no accepted delivery to extract knowledge from or teach from, only a
    rejected one. Only the committee opinion document is generated, for the audit trail of why
    the demand closed this way. See docs/decisions/0026-pause-approve-reject-committee-
    recommendations.md.
    """
    run = deps.pipeline_repo.get_run_by_demand(demand.id)
    if run is None or run.status != str(DemandStatus.NEEDS_HUMAN_REVIEW):
        raise ValueError(
            f"demand={demand.id} is not awaiting human review "
            f"(run status: {run.status if run else 'no pipeline run'})"
        )

    decisions = deps.pipeline_repo.list_committee_decisions(run.id)
    if not decisions:
        raise ValueError(f"demand={demand.id} has no committee decision to reject")
    decision = decisions[-1]

    execution_stages = [s for s in deps.pipeline_repo.list_stages(run.id) if s.stage_type == StageType.SPECIALIST_EXECUTION]
    if not execution_stages:
        raise ValueError(f"demand={demand.id} has no specialist_execution stage to reject")
    last_stage = max(execution_stages, key=lambda s: s.round_number)
    executions = deps.pipeline_repo.list_executions(last_stage.id)

    deps.pipeline_repo.reject_committee_decision(decision.id, rejected_by, justification)
    deps.commit()
    logger.info("demand=%s round=%s human-rejected by=%r", demand.id, decision.round_number, rejected_by)

    _run_documentation_stage(deps, run, demand, decision, executions)
    _run_completion_stage(deps, run)

    deps.pipeline_repo.finish_run(run.id, str(DemandStatus.REJECTED))
    deps.commit()
    return run
