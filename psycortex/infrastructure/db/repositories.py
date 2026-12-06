"""Concrete repositories: translate between ORM models (models.py) and domain dataclasses
(domain/entities.py), and implement the Protocols declared in domain/ports.py.

Each repository is constructed with a single SQLAlchemy Session, scoped to one use-case call
(see infrastructure/db/base.py:session_scope). Application services own the session lifetime.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from psycortex.domain.entities import (
    AuditFinding,
    AuditRun,
    CodeAccessLogEntry,
    SystemWarningEntry,
    CommitteeDecision,
    Demand,
    DemandFileArtifact,
    DeploymentRun,
    DeploymentStepResult,
    DocumentArtifact,
    EvolutionSuggestion,
    IndividualVerdict,
    KnowledgeEntry,
    LearningHistoryEntry,
    MentorReview,
    PipelineRun,
    PipelineStage,
    PlaybookSnapshot,
    Project,
    ResearchedComponent,
    SecretScanFinding,
    SecretScanRun,
    SpecialistDefinition,
    SpecialistExecution,
    TechnicalDecision,
)
from psycortex.domain.ports import DecisionRecordView
from psycortex.infrastructure.llm import json_extract
from psycortex.domain.enums import AuditCategory, AuditSeverity, CommitteeVerdict, DeploymentAction, KnowledgeStatus, StageStatus
from psycortex.infrastructure.db import models as m


# --- mapping helpers (ORM -> domain) --------------------------------------------------------


def _project(row: m.ProjectModel) -> Project:
    return Project(
        id=row.id,
        slug=row.slug,
        name=row.name,
        docgen_config=row.docgen_config,
        repository_path=row.repository_path,
        github_repo=row.github_repo,
        mentor_review_mode_enabled=bool(row.mentor_review_mode_enabled),
        git_diff_trigger_mode=row.git_diff_trigger_mode,
        deployment_profile=row.deployment_profile or {},
        specialist_concurrency=row.specialist_concurrency,
        created_at=row.created_at,
    )


def _specialist(row: m.SpecialistDefinitionModel) -> SpecialistDefinition:
    return SpecialistDefinition(
        id=row.id,
        project_id=row.project_id,
        key=row.key,
        role=row.role,
        system_prompt_body=row.system_prompt_body,
        trigger_keywords=row.trigger_keywords,
        trigger_demand_types=row.trigger_demand_types,
        reference_docs=row.reference_docs,
        is_committee_eligible=row.is_committee_eligible,
        always_include_in_committee_for=row.always_include_in_committee_for,
        model_override=row.model_override,
        model_tier=row.model_tier,
        version=row.version,
        active=row.active,
    )


def _demand(row: m.DemandModel) -> Demand:
    return Demand(
        id=row.id,
        project_id=row.project_id,
        title=row.title,
        description=row.description,
        submitted_by=row.submitted_by,
        consult_repository=row.consult_repository,
        submitted_by_level=row.submitted_by_level,
        status=row.status,
        created_at=row.created_at,
        completed_at=row.completed_at,
        origin_demand_id=row.origin_demand_id,
        analyzed_commit=row.analyzed_commit,
        base_commit=row.base_commit,
        origin_context=row.origin_context,
        business_notes=row.business_notes,
        external_reference=row.external_reference,
        external_reference_key=row.external_reference_key,
        evidence_post_error=row.evidence_post_error,
    )


def _run(row: m.PipelineRunModel) -> PipelineRun:
    return PipelineRun(id=row.id, demand_id=row.demand_id, started_at=row.started_at, finished_at=row.finished_at, status=row.status)


def _stage(row: m.PipelineStageModel) -> PipelineStage:
    return PipelineStage(
        id=row.id,
        pipeline_run_id=row.pipeline_run_id,
        stage_type=row.stage_type,
        round_number=row.round_number,
        status=row.status,
        started_at=row.started_at,
        finished_at=row.finished_at,
        input_json=row.input_json,
        output_json=row.output_json,
        error=row.error,
    )


def _execution(row: m.SpecialistExecutionModel) -> SpecialistExecution:
    return SpecialistExecution(
        id=row.id,
        pipeline_stage_id=row.pipeline_stage_id,
        audit_run_id=row.audit_run_id,
        specialist_id=row.specialist_id,
        specialist_key_snapshot=row.specialist_key_snapshot,
        specialist_role_snapshot=row.specialist_role_snapshot,
        prompt_sent=row.prompt_sent,
        raw_output=row.raw_output,
        model_used=row.model_used,
        provider_used=row.provider_used,
        started_at=row.started_at,
        finished_at=row.finished_at,
        status=row.status,
        usage_json=row.usage_json,
        error=row.error,
        confidence=row.confidence,
        confidence_rationale=row.confidence_rationale,
        playbook_snapshot_hash=row.playbook_snapshot_hash,
        via_batch=row.via_batch,
        blocked=row.blocked,
        blocked_reason=row.blocked_reason,
    )


def _playbook_snapshot(row: m.PlaybookSnapshotModel) -> PlaybookSnapshot:
    return PlaybookSnapshot(
        id=row.id,
        project_id=row.project_id,
        content_hash=row.content_hash,
        specialist_key=row.specialist_key,
        playbook_ids=row.playbook_ids,
        guidance_text=row.guidance_text,
        first_seen_at=row.first_seen_at,
    )


def _committee_decision(row: m.CommitteeDecisionModel) -> CommitteeDecision:
    return CommitteeDecision(
        id=row.id,
        pipeline_run_id=row.pipeline_run_id,
        round_number=row.round_number,
        change_types=row.change_types,
        participating_specialist_ids=row.participating_specialist_ids,
        individual_verdicts=[IndividualVerdict(**{**v, "status": CommitteeVerdict(v["status"])}) for v in row.individual_verdicts],
        consolidated_verdict=CommitteeVerdict(row.consolidated_verdict),
        summary=row.summary,
        approved_items=row.approved_items,
        rejected_items=row.rejected_items,
        risks=row.risks,
        pending_items=row.pending_items,
        recommendations=row.recommendations,
        created_at=row.created_at,
        approved_by=row.approved_by,
        approval_justification=row.approval_justification,
        approved_at=row.approved_at,
        paused_by=row.paused_by,
        paused_at=row.paused_at,
        rejected_by=row.rejected_by,
        rejection_justification=row.rejection_justification,
        rejected_at=row.rejected_at,
    )


def _component(row: m.ResearchedComponentModel) -> ResearchedComponent:
    return ResearchedComponent(
        id=row.id,
        demand_id=row.demand_id,
        name=row.name,
        kind=row.kind,
        reason=row.reason,
        responsible_specialist_id=row.responsible_specialist_id,
        adopted_solution=row.adopted_solution,
        created_at=row.created_at,
    )


def _technical_decision(row: m.TechnicalDecisionModel) -> TechnicalDecision:
    return TechnicalDecision(
        id=row.id,
        project_id=row.project_id,
        demand_id=row.demand_id,
        scope=row.scope,
        title=row.title,
        context=row.context,
        decision=row.decision,
        alternatives_considered=row.alternatives_considered,
        consequences=row.consequences,
        is_adr=row.is_adr,
        status=row.status,
        related_docs=row.related_docs,
        created_at=row.created_at,
    )


def _knowledge_entry(row: m.KnowledgeEntryModel) -> KnowledgeEntry:
    return KnowledgeEntry(
        id=row.id,
        project_id=row.project_id,
        demand_id=row.demand_id,
        title=row.title,
        status=KnowledgeStatus(row.status),
        context=row.context,
        symptoms=row.symptoms,
        root_cause=row.root_cause,
        fix_or_alternatives=row.fix_or_alternatives,
        committee_ref_id=row.committee_ref_id,
        lessons_learned=row.lessons_learned,
        docs_to_update=row.docs_to_update,
        promoted_doc_id=row.promoted_doc_id,
        archived=row.archived,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _learning_entry(row: m.LearningHistoryEntryModel) -> LearningHistoryEntry:
    return LearningHistoryEntry(
        id=row.id,
        project_id=row.project_id,
        date=row.date,
        theme=row.theme,
        level=row.level,
        source_demand_id=row.source_demand_id,
        selection_criterion=row.selection_criterion,
        created_at=row.created_at,
    )


def _document(row: m.DocumentArtifactModel) -> DocumentArtifact:
    return DocumentArtifact(
        id=row.id,
        project_id=row.project_id,
        demand_id=row.demand_id,
        doc_type=row.doc_type,
        title=row.title,
        source_markdown=row.source_markdown,
        rendered_formats=row.rendered_formats,
        created_at=row.created_at,
    )


# --- repositories ----------------------------------------------------------------------------


class SqlProjectRepository:
    def __init__(self, session: Session):
        self._s = session

    def get_by_slug(self, slug: str) -> Project | None:
        row = self._s.execute(select(m.ProjectModel).where(m.ProjectModel.slug == slug)).scalar_one_or_none()
        return _project(row) if row else None

    def get_by_id(self, project_id: int) -> Project | None:
        row = self._s.get(m.ProjectModel, project_id)
        return _project(row) if row else None

    def list_all(self) -> list[Project]:
        rows = self._s.execute(select(m.ProjectModel).order_by(m.ProjectModel.slug)).scalars().all()
        return [_project(row) for row in rows]

    def create(self, project: Project) -> Project:
        row = m.ProjectModel(
            slug=project.slug, name=project.name, docgen_config=project.docgen_config,
            repository_path=project.repository_path, github_repo=project.github_repo,
        )
        self._s.add(row)
        self._s.flush()
        return _project(row)

    def update_repository_path(self, project_id: int, repository_path: str | None) -> None:
        row = self._s.get(m.ProjectModel, project_id)
        if row is None:
            return
        row.repository_path = repository_path
        self._s.flush()

    def update_github_repo(self, project_id: int, github_repo: str | None) -> None:
        row = self._s.get(m.ProjectModel, project_id)
        if row is None:
            return
        row.github_repo = github_repo
        self._s.flush()

    def update_mentor_review_mode(self, project_id: int, enabled: bool) -> None:
        row = self._s.get(m.ProjectModel, project_id)
        if row is None:
            return
        row.mentor_review_mode_enabled = enabled
        self._s.flush()

    def update_git_diff_trigger_mode(self, project_id: int, mode: str) -> None:
        row = self._s.get(m.ProjectModel, project_id)
        if row is None:
            return
        row.git_diff_trigger_mode = mode
        self._s.flush()

    def update_deployment_profile(self, project_id: int, profile: dict) -> None:
        row = self._s.get(m.ProjectModel, project_id)
        if row is None:
            return
        row.deployment_profile = profile
        self._s.flush()

    def update_specialist_concurrency(self, project_id: int, concurrency: int) -> None:
        row = self._s.get(m.ProjectModel, project_id)
        if row is None:
            return
        row.specialist_concurrency = concurrency
        self._s.flush()

    def list_specialists(self, project_id: int, active_only: bool = True) -> list[SpecialistDefinition]:
        stmt = select(m.SpecialistDefinitionModel).where(m.SpecialistDefinitionModel.project_id == project_id)
        if active_only:
            # `.is_(True)` compiles to `IS 1` on some dialects (invalid T-SQL on SQL Server —
            # found 2026-09-12 exercising this against a real MSSQL backend for the first time;
            # SQLite's lenient parser had let it slide). Using the boolean column directly as the
            # predicate compiles to a portable `= 1`/`= true` on every dialect.
            stmt = stmt.where(m.SpecialistDefinitionModel.active)
        rows = self._s.execute(stmt).scalars().all()
        return [_specialist(r) for r in rows]

    def upsert_specialist(self, specialist: SpecialistDefinition) -> SpecialistDefinition:
        row = self._s.execute(
            select(m.SpecialistDefinitionModel).where(
                m.SpecialistDefinitionModel.project_id == specialist.project_id,
                m.SpecialistDefinitionModel.key == specialist.key,
            )
        ).scalar_one_or_none()
        if row is None:
            row = m.SpecialistDefinitionModel(project_id=specialist.project_id, key=specialist.key)
            self._s.add(row)
        row.role = specialist.role
        row.system_prompt_body = specialist.system_prompt_body
        row.trigger_keywords = specialist.trigger_keywords
        row.trigger_demand_types = specialist.trigger_demand_types
        row.reference_docs = specialist.reference_docs
        row.is_committee_eligible = specialist.is_committee_eligible
        row.always_include_in_committee_for = specialist.always_include_in_committee_for
        row.model_override = specialist.model_override
        row.model_tier = specialist.model_tier
        row.version = specialist.version
        row.active = specialist.active
        self._s.flush()
        return _specialist(row)


class SqlDemandRepository:
    def __init__(self, session: Session):
        self._s = session

    def create(self, demand: Demand) -> Demand:
        row = m.DemandModel(
            project_id=demand.project_id,
            title=demand.title,
            description=demand.description,
            submitted_by=demand.submitted_by,
            consult_repository=demand.consult_repository,
            submitted_by_level=demand.submitted_by_level,
            origin_demand_id=demand.origin_demand_id,
            analyzed_commit=demand.analyzed_commit,
            base_commit=demand.base_commit,
            origin_context=demand.origin_context,
            business_notes=demand.business_notes,
            external_reference=demand.external_reference,
            external_reference_key=demand.external_reference_key,
            status=str(demand.status),
        )
        self._s.add(row)
        self._s.flush()
        return _demand(row)

    def get(self, demand_id: int) -> Demand | None:
        row = self._s.get(m.DemandModel, demand_id)
        return _demand(row) if row else None

    def update_status(self, demand_id: int, status: str, completed_at=None, clear_completed_at: bool = False) -> None:
        row = self._s.get(m.DemandModel, demand_id)
        if row is None:
            return
        row.status = status
        if clear_completed_at:
            row.completed_at = None
        elif completed_at is not None:
            row.completed_at = completed_at
        self._s.flush()

    def transition_status(self, demand_id: int, expected: str, status: str) -> bool:
        """PLANO-DIFSEC E6: moves the demand to `status` only if it is still in `expected` — one
        UPDATE ... WHERE, so of two concurrent callers exactly one wins."""
        result = self._s.execute(
            update(m.DemandModel)
            .where(m.DemandModel.id == demand_id, m.DemandModel.status == expected)
            .values(status=status)
            .execution_options(synchronize_session=False)
        )
        self._s.flush()
        row = self._s.get(m.DemandModel, demand_id)
        if row is not None:
            self._s.refresh(row)
        return (result.rowcount or 0) == 1

    def update_description(self, demand_id: int, description: str) -> None:
        """PLANO-DIFSEC E7: the reduced diff a review's specialists actually received."""
        row = self._s.get(m.DemandModel, demand_id)
        if row is not None:
            row.description = description
            self._s.flush()

    def update_business_notes(self, demand_id: int, business_notes: str | None) -> Demand | None:
        row = self._s.get(m.DemandModel, demand_id)
        if row is None:
            return None
        row.business_notes = business_notes
        self._s.flush()
        return _demand(row)

    def list_for_project(self, project_id: int) -> list[Demand]:
        rows = self._s.execute(
            select(m.DemandModel).where(m.DemandModel.project_id == project_id).order_by(m.DemandModel.created_at.desc())
        ).scalars().all()
        return [_demand(r) for r in rows]

    def list_corrections(self, demand_id: int) -> list[Demand]:
        rows = self._s.execute(
            select(m.DemandModel).where(m.DemandModel.origin_demand_id == demand_id).order_by(m.DemandModel.created_at)
        ).scalars().all()
        return [_demand(r) for r in rows]

    def get_by_external_reference_key(self, key: str) -> Demand | None:
        row = self._s.execute(
            select(m.DemandModel).where(m.DemandModel.external_reference_key == key)
        ).scalar_one_or_none()
        return _demand(row) if row else None

    def set_external_reference(self, demand_id: int, external_reference: dict, external_reference_key: str | None = None) -> None:
        row = self._s.get(m.DemandModel, demand_id)
        if row is None:
            return
        row.external_reference = external_reference
        row.external_reference_key = external_reference_key
        self._s.flush()

    def set_evidence_post_error(self, demand_id: int, error: str | None) -> None:
        row = self._s.get(m.DemandModel, demand_id)
        if row is None:
            return
        row.evidence_post_error = error
        self._s.flush()


class SqlPipelineRepository:
    def __init__(self, session: Session):
        self._s = session

    def create_run(self, run: PipelineRun) -> PipelineRun:
        row = m.PipelineRunModel(demand_id=run.demand_id, status=str(run.status))
        self._s.add(row)
        self._s.flush()
        return _run(row)

    def get_run_by_demand(self, demand_id: int) -> PipelineRun | None:
        row = self._s.execute(select(m.PipelineRunModel).where(m.PipelineRunModel.demand_id == demand_id)).scalar_one_or_none()
        return _run(row) if row else None

    def list_runs_for_project(self, project_id: int) -> list[PipelineRun]:
        rows = self._s.execute(
            select(m.PipelineRunModel)
            .join(m.DemandModel, m.DemandModel.id == m.PipelineRunModel.demand_id)
            .where(m.DemandModel.project_id == project_id)
        ).scalars().all()
        return [_run(r) for r in rows]

    def finish_run(self, run_id: int, status: str) -> None:
        from datetime import datetime, timezone

        row = self._s.get(m.PipelineRunModel, run_id)
        if row is None:
            return
        row.status = status
        row.finished_at = datetime.now(timezone.utc)
        self._s.flush()

    def delete_run(self, run_id: int) -> None:
        """ADR-0032: wipes one pipeline run — its committee decisions, specialist executions and
        stages, then the run itself — used by application/demand_service.py:redo_analysis to
        discard a run an infrastructure failure (provider outage, rate limit) left in an
        inconsistent state, so the demand can be reprocessed from scratch without stale rows from
        the broken attempt sitting next to the new ones. `PipelineRunModel.demand_id` is unique,
        so this must run before create_run is called again for the same demand."""
        stage_ids = [
            row[0]
            for row in self._s.execute(select(m.PipelineStageModel.id).where(m.PipelineStageModel.pipeline_run_id == run_id)).all()
        ]
        if stage_ids:
            self._s.execute(delete(m.SpecialistExecutionModel).where(m.SpecialistExecutionModel.pipeline_stage_id.in_(stage_ids)))
        self._s.execute(delete(m.CommitteeDecisionModel).where(m.CommitteeDecisionModel.pipeline_run_id == run_id))
        self._s.execute(delete(m.PipelineStageModel).where(m.PipelineStageModel.pipeline_run_id == run_id))
        self._s.execute(delete(m.PipelineRunModel).where(m.PipelineRunModel.id == run_id))
        self._s.flush()

    def set_run_status(self, run_id: int, status: str, clear_finished_at: bool = False) -> None:
        """Pause/resume/reopen transitions (application/demand_service.py) — unlike finish_run,
        never touches finished_at unless `clear_finished_at` is explicit: pausing/resuming a
        demand isn't a new terminal outcome, and reopening one un-terminates it, so its previous
        finished_at would otherwise misreport how long the (still-open) run has actually taken."""
        row = self._s.get(m.PipelineRunModel, run_id)
        if row is None:
            return
        row.status = status
        if clear_finished_at:
            row.finished_at = None
        self._s.flush()

    def create_stage(self, stage: PipelineStage) -> PipelineStage:
        row = m.PipelineStageModel(
            pipeline_run_id=stage.pipeline_run_id,
            stage_type=str(stage.stage_type),
            round_number=stage.round_number,
            status=str(stage.status),
            input_json=stage.input_json,
            output_json=stage.output_json,
        )
        self._s.add(row)
        self._s.flush()
        return _stage(row)

    def finish_stage(self, stage_id: int, status: str, output_json: dict, error: str | None = None) -> None:
        from datetime import datetime, timezone

        row = self._s.get(m.PipelineStageModel, stage_id)
        if row is None:
            return
        row.status = status
        row.output_json = output_json
        row.error = error
        row.finished_at = datetime.now(timezone.utc)
        self._s.flush()

    def list_stages(self, pipeline_run_id: int) -> list[PipelineStage]:
        rows = self._s.execute(
            select(m.PipelineStageModel)
            .where(m.PipelineStageModel.pipeline_run_id == pipeline_run_id)
            .order_by(m.PipelineStageModel.id)
        ).scalars().all()
        return [_stage(r) for r in rows]

    def create_execution(self, execution: SpecialistExecution) -> SpecialistExecution:
        row = m.SpecialistExecutionModel(
            pipeline_stage_id=execution.pipeline_stage_id,
            audit_run_id=execution.audit_run_id,
            specialist_id=execution.specialist_id,
            specialist_key_snapshot=execution.specialist_key_snapshot,
            specialist_role_snapshot=execution.specialist_role_snapshot,
            prompt_sent=execution.prompt_sent,
            raw_output=execution.raw_output,
            model_used=execution.model_used,
            provider_used=execution.provider_used,
            status=str(execution.status),
            usage_json=execution.usage_json,
            error=execution.error,
            confidence=execution.confidence,
            confidence_rationale=execution.confidence_rationale,
            playbook_snapshot_hash=execution.playbook_snapshot_hash,
            via_batch=execution.via_batch,
            blocked=execution.blocked,
            blocked_reason=execution.blocked_reason,
        )
        self._s.add(row)
        self._s.flush()
        return _execution(row)

    def finish_execution(self, execution: SpecialistExecution) -> SpecialistExecution:
        """Updates a row created earlier by create_execution (status RUNNING, empty output) with
        its resolved outcome — see specialist_runner.py:execute_and_persist. Lets a caller commit
        right after create_execution so the row (and its status) is visible to other DB
        connections (the trace endpoint) for the whole duration of the call, then commit again
        here once it resolves — never one commit only after the fact, which is what made the
        esteira unable to show which agent is currently running."""
        from datetime import timezone

        row = self._s.get(m.SpecialistExecutionModel, execution.id)
        if row is None:
            return execution
        row.raw_output = execution.raw_output
        row.model_used = execution.model_used
        row.provider_used = execution.provider_used
        row.status = str(execution.status)
        row.usage_json = execution.usage_json
        row.error = execution.error
        row.confidence = execution.confidence
        row.confidence_rationale = execution.confidence_rationale
        row.blocked = execution.blocked
        row.blocked_reason = execution.blocked_reason
        row.finished_at = datetime.now(timezone.utc)
        self._s.flush()
        return _execution(row)

    def list_executions(self, pipeline_stage_id: int) -> list[SpecialistExecution]:
        rows = self._s.execute(
            select(m.SpecialistExecutionModel).where(m.SpecialistExecutionModel.pipeline_stage_id == pipeline_stage_id)
        ).scalars().all()
        return [_execution(r) for r in rows]

    def list_executions_for_run(self, pipeline_run_id: int) -> list[SpecialistExecution]:
        rows = self._s.execute(
            select(m.SpecialistExecutionModel)
            .join(m.PipelineStageModel, m.SpecialistExecutionModel.pipeline_stage_id == m.PipelineStageModel.id)
            .where(m.PipelineStageModel.pipeline_run_id == pipeline_run_id)
        ).scalars().all()
        return [_execution(r) for r in rows]

    def list_executions_for_audit_run(self, audit_run_id: int) -> list[SpecialistExecution]:
        rows = self._s.execute(
            select(m.SpecialistExecutionModel).where(m.SpecialistExecutionModel.audit_run_id == audit_run_id)
        ).scalars().all()
        return [_execution(r) for r in rows]

    def create_committee_decision(self, decision: CommitteeDecision) -> CommitteeDecision:
        row = m.CommitteeDecisionModel(
            pipeline_run_id=decision.pipeline_run_id,
            round_number=decision.round_number,
            change_types=decision.change_types,
            participating_specialist_ids=decision.participating_specialist_ids,
            individual_verdicts=[vars(v) | {"status": str(v.status)} for v in decision.individual_verdicts],
            consolidated_verdict=str(decision.consolidated_verdict),
            summary=decision.summary,
            approved_items=decision.approved_items,
            rejected_items=decision.rejected_items,
            risks=decision.risks,
            pending_items=decision.pending_items,
            recommendations=decision.recommendations,
        )
        self._s.add(row)
        self._s.flush()
        return _committee_decision(row)

    def approve_committee_decision(self, decision_id: int, approved_by: str, justification: str) -> None:
        from datetime import datetime, timezone

        row = self._s.get(m.CommitteeDecisionModel, decision_id)
        if row is None:
            return
        row.approved_by = approved_by
        row.approval_justification = justification
        row.approved_at = datetime.now(timezone.utc)
        self._s.flush()

    def pause_committee_decision(self, decision_id: int, paused_by: str) -> None:
        from datetime import datetime, timezone

        row = self._s.get(m.CommitteeDecisionModel, decision_id)
        if row is None:
            return
        row.paused_by = paused_by
        row.paused_at = datetime.now(timezone.utc)
        self._s.flush()

    def reject_committee_decision(self, decision_id: int, rejected_by: str, justification: str) -> None:
        from datetime import datetime, timezone

        row = self._s.get(m.CommitteeDecisionModel, decision_id)
        if row is None:
            return
        row.rejected_by = rejected_by
        row.rejection_justification = justification
        row.rejected_at = datetime.now(timezone.utc)
        self._s.flush()

    def list_committee_decisions(self, pipeline_run_id: int) -> list[CommitteeDecision]:
        rows = self._s.execute(
            select(m.CommitteeDecisionModel)
            .where(m.CommitteeDecisionModel.pipeline_run_id == pipeline_run_id)
            .order_by(m.CommitteeDecisionModel.round_number)
        ).scalars().all()
        return [_committee_decision(r) for r in rows]


def _audit_run(row: m.AuditRunModel) -> AuditRun:
    return AuditRun(
        id=row.id,
        project_id=row.project_id,
        status=row.status,
        started_at=row.started_at,
        finished_at=row.finished_at,
        error=row.error,
    )


def _audit_finding(row: m.AuditFindingModel) -> AuditFinding:
    return AuditFinding(
        id=row.id,
        audit_run_id=row.audit_run_id,
        specialist_key=row.specialist_key,
        severity=AuditSeverity(row.severity),
        category=AuditCategory(row.category),
        location=row.location,
        description=row.description,
        recommendation=row.recommendation,
        confidence=row.confidence,
        created_at=row.created_at,
    )


def _secret_scan_run(row: m.SecretScanRunModel) -> SecretScanRun:
    return SecretScanRun(
        id=row.id,
        project_id=row.project_id,
        status=row.status,
        files_scanned=row.files_scanned,
        findings_count=row.findings_count,
        started_at=row.started_at,
        finished_at=row.finished_at,
        error=row.error,
    )


def _secret_scan_finding(row: m.SecretScanFindingModel) -> SecretScanFinding:
    return SecretScanFinding(
        id=row.id,
        scan_run_id=row.scan_run_id,
        file_path=row.file_path,
        line_number=row.line_number,
        pattern_name=row.pattern_name,
        created_at=row.created_at,
    )


def _evolution_suggestion(row: m.EvolutionSuggestionModel) -> EvolutionSuggestion:
    return EvolutionSuggestion(
        id=row.id,
        project_id=row.project_id,
        specialist_key=row.specialist_key,
        change_type=row.change_type,
        pattern_description=row.pattern_description,
        supporting_round_count=row.supporting_round_count,
        evidence_committee_decision_ids=row.evidence_committee_decision_ids,
        suggested_action=row.suggested_action,
        status=row.status,
        created_at=row.created_at,
        reviewed_at=row.reviewed_at,
    )


def _mentor_review(row: m.MentorReviewModel) -> MentorReview:
    return MentorReview(
        id=row.id,
        project_id=row.project_id,
        demand_id=row.demand_id,
        explanation_markdown=row.explanation_markdown,
        quiz=row.quiz_json,
        answers=row.answers_json,
        needs_observation=row.needs_observation,
        answered_by=row.answered_by,
        answered_by_level=row.answered_by_level,
        created_at=row.created_at,
        answered_at=row.answered_at,
    )


class SqlAuditRepository:
    """Módulo 09 (Auditor, ADR-0011): AuditRun/AuditFinding are append-only, same
    immutable-by-construction convention as SpecialistExecution/CommitteeDecision — only
    `finish_run` ever updates an existing row, and only its status/finished_at/error fields."""

    def __init__(self, session: Session):
        self._s = session

    def create_run(self, run: AuditRun) -> AuditRun:
        row = m.AuditRunModel(project_id=run.project_id, status=str(run.status))
        self._s.add(row)
        self._s.flush()
        return _audit_run(row)

    def finish_run(self, run_id: int, status: str, error: str | None = None) -> None:
        row = self._s.get(m.AuditRunModel, run_id)
        if row is None:
            return
        row.status = str(status)
        row.finished_at = datetime.utcnow()
        row.error = error
        self._s.flush()

    def get_run(self, run_id: int) -> AuditRun | None:
        row = self._s.get(m.AuditRunModel, run_id)
        return _audit_run(row) if row else None

    def list_runs_for_project(self, project_id: int) -> list[AuditRun]:
        rows = self._s.execute(
            select(m.AuditRunModel).where(m.AuditRunModel.project_id == project_id).order_by(m.AuditRunModel.started_at.desc())
        ).scalars().all()
        return [_audit_run(r) for r in rows]

    def create_finding(self, finding: AuditFinding) -> AuditFinding:
        row = m.AuditFindingModel(
            audit_run_id=finding.audit_run_id,
            specialist_key=finding.specialist_key,
            severity=str(finding.severity),
            category=str(finding.category),
            location=finding.location,
            description=finding.description,
            recommendation=finding.recommendation,
            confidence=finding.confidence,
        )
        self._s.add(row)
        self._s.flush()
        return _audit_finding(row)

    def list_findings_for_run(self, run_id: int) -> list[AuditFinding]:
        rows = self._s.execute(select(m.AuditFindingModel).where(m.AuditFindingModel.audit_run_id == run_id)).scalars().all()
        return [_audit_finding(r) for r in rows]


class SqlSecretScanRepository:
    """Módulo Scanner de Segredos: append-only, same shape as SqlAuditRepository above — only
    `finish_run` ever updates an existing row, and only its status/files_scanned/findings_count/
    finished_at/error fields."""

    def __init__(self, session: Session):
        self._s = session

    def create_run(self, run: SecretScanRun) -> SecretScanRun:
        row = m.SecretScanRunModel(project_id=run.project_id, status=str(run.status))
        self._s.add(row)
        self._s.flush()
        return _secret_scan_run(row)

    def finish_run(self, run_id: int, status: str, files_scanned: int = 0, findings_count: int = 0, error: str | None = None) -> None:
        row = self._s.get(m.SecretScanRunModel, run_id)
        if row is None:
            return
        row.status = str(status)
        row.files_scanned = files_scanned
        row.findings_count = findings_count
        row.finished_at = datetime.utcnow()
        row.error = error
        self._s.flush()

    def get_run(self, run_id: int) -> SecretScanRun | None:
        row = self._s.get(m.SecretScanRunModel, run_id)
        return _secret_scan_run(row) if row else None

    def list_runs_for_project(self, project_id: int) -> list[SecretScanRun]:
        rows = self._s.execute(
            select(m.SecretScanRunModel).where(m.SecretScanRunModel.project_id == project_id).order_by(m.SecretScanRunModel.started_at.desc())
        ).scalars().all()
        return [_secret_scan_run(r) for r in rows]

    def create_finding(self, finding: SecretScanFinding) -> SecretScanFinding:
        row = m.SecretScanFindingModel(
            scan_run_id=finding.scan_run_id,
            file_path=finding.file_path,
            line_number=finding.line_number,
            pattern_name=finding.pattern_name,
        )
        self._s.add(row)
        self._s.flush()
        return _secret_scan_finding(row)

    def list_findings_for_run(self, run_id: int) -> list[SecretScanFinding]:
        rows = self._s.execute(select(m.SecretScanFindingModel).where(m.SecretScanFindingModel.scan_run_id == run_id)).scalars().all()
        return [_secret_scan_finding(r) for r in rows]


class SqlEvolutionRepository:
    """Módulo 15 (Inteligência Evolutiva): append-only except for `update_status`, which only
    ever touches status/reviewed_at — see domain/entities.py:EvolutionSuggestion for the
    one-row-per-pattern dedup contract this repository enforces via a unique constraint."""

    def __init__(self, session: Session):
        self._s = session

    def create_suggestion(self, suggestion: EvolutionSuggestion) -> EvolutionSuggestion:
        row = m.EvolutionSuggestionModel(
            project_id=suggestion.project_id,
            specialist_key=suggestion.specialist_key,
            change_type=suggestion.change_type,
            pattern_description=suggestion.pattern_description,
            supporting_round_count=suggestion.supporting_round_count,
            evidence_committee_decision_ids=suggestion.evidence_committee_decision_ids,
            suggested_action=suggestion.suggested_action,
            status=suggestion.status,
        )
        self._s.add(row)
        self._s.flush()
        return _evolution_suggestion(row)

    def get_by_id(self, suggestion_id: int) -> EvolutionSuggestion | None:
        row = self._s.get(m.EvolutionSuggestionModel, suggestion_id)
        return _evolution_suggestion(row) if row else None

    def get_by_pattern_key(self, project_id: int, specialist_key: str, change_type: str) -> EvolutionSuggestion | None:
        row = self._s.execute(
            select(m.EvolutionSuggestionModel).where(
                m.EvolutionSuggestionModel.project_id == project_id,
                m.EvolutionSuggestionModel.specialist_key == specialist_key,
                m.EvolutionSuggestionModel.change_type == change_type,
            )
        ).scalar_one_or_none()
        return _evolution_suggestion(row) if row else None

    def list_for_project(self, project_id: int, status: str | None = None) -> list[EvolutionSuggestion]:
        query = select(m.EvolutionSuggestionModel).where(m.EvolutionSuggestionModel.project_id == project_id)
        if status is not None:
            query = query.where(m.EvolutionSuggestionModel.status == status)
        rows = self._s.execute(query.order_by(m.EvolutionSuggestionModel.created_at.desc())).scalars().all()
        return [_evolution_suggestion(r) for r in rows]

    def update_status(self, suggestion_id: int, status: str) -> None:
        from datetime import datetime, timezone

        row = self._s.get(m.EvolutionSuggestionModel, suggestion_id)
        if row is None:
            return
        row.status = status
        row.reviewed_at = datetime.now(timezone.utc)
        self._s.flush()


class SqlMentorReviewRepository:
    """Modo Mentor (post-delivery explanation + quiz) — see domain/ports.py:MentorReviewRepository
    for the create-once/update-only-the-answer contract this mirrors from SqlEvolutionRepository."""

    def __init__(self, session: Session):
        self._s = session

    def create(self, review: MentorReview) -> MentorReview:
        row = m.MentorReviewModel(
            project_id=review.project_id,
            demand_id=review.demand_id,
            explanation_markdown=review.explanation_markdown,
            quiz_json=review.quiz,
            answers_json=review.answers,
            needs_observation=review.needs_observation,
        )
        self._s.add(row)
        self._s.flush()
        return _mentor_review(row)

    def get_by_demand(self, demand_id: int) -> MentorReview | None:
        row = self._s.execute(
            select(m.MentorReviewModel).where(m.MentorReviewModel.demand_id == demand_id)
        ).scalar_one_or_none()
        return _mentor_review(row) if row else None

    def delete_for_demand(self, demand_id: int) -> None:
        """ADR-0032: used by application/demand_service.py:redo_analysis — without this, a
        redo that reaches COMPLETED again and regenerates a Modo Mentor review would violate
        MentorReviewModel's uq_mentor_review_demand unique constraint against the stale row."""
        self._s.execute(delete(m.MentorReviewModel).where(m.MentorReviewModel.demand_id == demand_id))
        self._s.flush()

    def submit_answers(
        self, review_id: int, answers: list[int], needs_observation: bool,
        answered_by: str | None = None, answered_by_level: str | None = None,
    ) -> MentorReview | None:
        from datetime import timezone

        row = self._s.get(m.MentorReviewModel, review_id)
        if row is None:
            return None
        row.answers_json = answers
        row.needs_observation = needs_observation
        row.answered_by = answered_by
        row.answered_by_level = answered_by_level
        row.answered_at = datetime.now(timezone.utc)
        self._s.flush()
        return _mentor_review(row)

    def list_needing_observation(self, project_id: int) -> list[MentorReview]:
        rows = self._s.execute(
            select(m.MentorReviewModel)
            # Same portable-boolean-predicate fix as list_specialists above.
            .where(m.MentorReviewModel.project_id == project_id, m.MentorReviewModel.needs_observation)
            .order_by(m.MentorReviewModel.answered_at.desc())
        ).scalars().all()
        return [_mentor_review(r) for r in rows]

    def list_answered_for_project(self, project_id: int) -> list[MentorReview]:
        """Every review someone has actually answered (answered_at is not None) — the source
        data for application/mentor_review_service.py:list_skill_summary's per-analyst
        aggregation."""
        rows = self._s.execute(
            select(m.MentorReviewModel)
            .where(m.MentorReviewModel.project_id == project_id, m.MentorReviewModel.answered_at.is_not(None))
            .order_by(m.MentorReviewModel.answered_at.desc())
        ).scalars().all()
        return [_mentor_review(r) for r in rows]


class SqlPlaybookSnapshotRepository:
    """ADR-0009 (Auditor): content-addressed, deterministic get-or-create — see
    domain/ports.py:PlaybookSnapshotRepository for why this is the one exception to the
    Graphiti-episode model everywhere else."""

    def __init__(self, session: Session):
        self._s = session

    def get_or_create(self, snapshot: PlaybookSnapshot) -> PlaybookSnapshot:
        row = self._s.execute(
            select(m.PlaybookSnapshotModel).where(
                m.PlaybookSnapshotModel.project_id == snapshot.project_id,
                m.PlaybookSnapshotModel.content_hash == snapshot.content_hash,
            )
        ).scalar_one_or_none()
        if row is None:
            row = m.PlaybookSnapshotModel(
                project_id=snapshot.project_id,
                content_hash=snapshot.content_hash,
                specialist_key=snapshot.specialist_key,
                playbook_ids=snapshot.playbook_ids,
                guidance_text=snapshot.guidance_text,
            )
            self._s.add(row)
            self._s.flush()
        return _playbook_snapshot(row)

    def get_by_hash(self, project_id: int, content_hash: str) -> PlaybookSnapshot | None:
        row = self._s.execute(
            select(m.PlaybookSnapshotModel).where(
                m.PlaybookSnapshotModel.project_id == project_id,
                m.PlaybookSnapshotModel.content_hash == content_hash,
            )
        ).scalar_one_or_none()
        return _playbook_snapshot(row) if row else None


class SqlKnowledgeRepository:
    def __init__(self, session: Session):
        self._s = session

    def add_component(self, component: ResearchedComponent) -> ResearchedComponent:
        row = m.ResearchedComponentModel(
            demand_id=component.demand_id,
            name=component.name,
            kind=str(component.kind),
            reason=component.reason,
            responsible_specialist_id=component.responsible_specialist_id,
            adopted_solution=component.adopted_solution,
        )
        self._s.add(row)
        self._s.flush()
        return _component(row)

    def list_components_for_demand(self, demand_id: int) -> list[ResearchedComponent]:
        rows = self._s.execute(select(m.ResearchedComponentModel).where(m.ResearchedComponentModel.demand_id == demand_id)).scalars().all()
        return [_component(r) for r in rows]

    def add_technical_decision(self, decision: TechnicalDecision) -> TechnicalDecision:
        row = m.TechnicalDecisionModel(
            project_id=decision.project_id,
            demand_id=decision.demand_id,
            scope=decision.scope,
            title=decision.title,
            context=decision.context,
            decision=decision.decision,
            alternatives_considered=decision.alternatives_considered,
            consequences=decision.consequences,
            is_adr=decision.is_adr,
            status=decision.status,
            related_docs=decision.related_docs,
        )
        self._s.add(row)
        self._s.flush()
        return _technical_decision(row)

    def list_technical_decisions_for_demand(self, demand_id: int) -> list[TechnicalDecision]:
        rows = self._s.execute(select(m.TechnicalDecisionModel).where(m.TechnicalDecisionModel.demand_id == demand_id)).scalars().all()
        return [_technical_decision(r) for r in rows]

    def add_knowledge_entry(self, entry: KnowledgeEntry) -> KnowledgeEntry:
        row = m.KnowledgeEntryModel(
            project_id=entry.project_id,
            demand_id=entry.demand_id,
            title=entry.title,
            status=str(entry.status),
            context=entry.context,
            symptoms=entry.symptoms,
            root_cause=entry.root_cause,
            fix_or_alternatives=entry.fix_or_alternatives,
            committee_ref_id=entry.committee_ref_id,
            lessons_learned=entry.lessons_learned,
            docs_to_update=entry.docs_to_update,
            promoted_doc_id=entry.promoted_doc_id,
            archived=entry.archived,
        )
        self._s.add(row)
        self._s.flush()
        return _knowledge_entry(row)

    def list_knowledge_entries_for_demand(self, demand_id: int) -> list[KnowledgeEntry]:
        rows = self._s.execute(select(m.KnowledgeEntryModel).where(m.KnowledgeEntryModel.demand_id == demand_id)).scalars().all()
        return [_knowledge_entry(r) for r in rows]

    def delete_for_demand(self, demand_id: int) -> None:
        """ADR-0032: used by application/demand_service.py:redo_analysis — every piece of
        knowledge_registration output derived from a run being discarded and reprocessed."""
        self._s.execute(delete(m.ResearchedComponentModel).where(m.ResearchedComponentModel.demand_id == demand_id))
        self._s.execute(delete(m.TechnicalDecisionModel).where(m.TechnicalDecisionModel.demand_id == demand_id))
        self._s.execute(delete(m.KnowledgeEntryModel).where(m.KnowledgeEntryModel.demand_id == demand_id))
        self._s.flush()


class SqlMentorRepository:
    def __init__(self, session: Session):
        self._s = session

    def add_learning_entry(self, entry: LearningHistoryEntry) -> LearningHistoryEntry:
        row = m.LearningHistoryEntryModel(
            project_id=entry.project_id,
            date=entry.date,
            theme=entry.theme,
            level=entry.level,
            source_demand_id=entry.source_demand_id,
            selection_criterion=str(entry.selection_criterion),
        )
        self._s.add(row)
        self._s.flush()
        return _learning_entry(row)

    def list_learning_history(self, project_id: int, theme_like: str | None = None) -> list[LearningHistoryEntry]:
        stmt = select(m.LearningHistoryEntryModel).where(m.LearningHistoryEntryModel.project_id == project_id)
        if theme_like:
            stmt = stmt.where(m.LearningHistoryEntryModel.theme.ilike(f"%{theme_like}%"))
        rows = self._s.execute(stmt.order_by(m.LearningHistoryEntryModel.date.desc())).scalars().all()
        return [_learning_entry(r) for r in rows]

    def delete_for_source_demand(self, demand_id: int) -> None:
        """ADR-0032: used by application/demand_service.py:redo_analysis."""
        self._s.execute(delete(m.LearningHistoryEntryModel).where(m.LearningHistoryEntryModel.source_demand_id == demand_id))
        self._s.flush()


class SqlDocumentRepository:
    def __init__(self, session: Session):
        self._s = session

    def add_document(self, document: DocumentArtifact) -> DocumentArtifact:
        row = m.DocumentArtifactModel(
            project_id=document.project_id,
            demand_id=document.demand_id,
            doc_type=str(document.doc_type),
            title=document.title,
            source_markdown=document.source_markdown,
            rendered_formats=document.rendered_formats,
        )
        self._s.add(row)
        self._s.flush()
        return _document(row)

    def list_documents_for_demand(self, demand_id: int) -> list[DocumentArtifact]:
        rows = self._s.execute(select(m.DocumentArtifactModel).where(m.DocumentArtifactModel.demand_id == demand_id)).scalars().all()
        return [_document(r) for r in rows]

    def get_document(self, document_id: int) -> DocumentArtifact | None:
        row = self._s.get(m.DocumentArtifactModel, document_id)
        return _document(row) if row else None

    def delete_documents_for_demand(self, demand_id: int) -> None:
        """ADR-0032: used by application/demand_service.py:redo_analysis — the committee opinion/
        daily study documents from a run being discarded and reprocessed."""
        self._s.execute(delete(m.DocumentArtifactModel).where(m.DocumentArtifactModel.demand_id == demand_id))
        self._s.flush()


def _display_role(specialist_key: str) -> str:
    """Best-effort human-readable role from a key (e.g. "security-engineer" -> "Security
    Engineer") — used instead of joining against specialist_definitions, since a
    SpecialistExecution's specialist_id can be None (e.g. the Mentor's in-code fallback) and the
    _snapshot fields already capture what actually ran, independent of that row's lifetime.
    """
    return specialist_key.replace("-", " ").replace("_", " ").title()


def _analysis_summary(raw_output: str, fallback_len: int = 280) -> str:
    """Specialist implementer responses are a single JSON object (see prompt_builder's
    _COMPONENT_SCHEMA) — pull the free-text "analysis" field for a plain-language summary rather
    than showing raw JSON on an external-facing consultation page; degrades to a truncated raw
    excerpt if the response wasn't valid JSON, never raises."""
    try:
        parsed = json_extract.extract_json(raw_output)
    except json_extract.JsonExtractionError:
        return raw_output[:fallback_len]
    analysis = parsed.get("analysis")
    return analysis if isinstance(analysis, str) and analysis else raw_output[:fallback_len]


class SqlDecisionLedgerQueryRepository:
    """ADR-0009 (Auditor): read-only projection over the existing immutable ledger
    (SpecialistExecution/CommitteeDecision) — never a new store. `search_decisions` is a plain SQL
    substring search here, not Graphiti-backed: tracing through the 3 existing add_episode call
    sites (knowledge registration, structural imports, mentor) showed none of them ingest
    specialist executions or committee verdicts as episodes today, so there is no real fact-to-row
    linkage yet for Graphiti's semantic search to resolve against — building that resolution
    speculatively, without a confirmed second consumer, would repeat exactly the mistake ADR-0008
    already caught once. Revisit if/when a decision-ledger episode source is added.
    """

    def __init__(self, session: Session):
        self._s = session

    def _specialist_analysis_records(self, project_id: int, since) -> list[DecisionRecordView]:
        stmt = (
            select(m.SpecialistExecutionModel, m.DemandModel.title)
            .join(m.PipelineStageModel, m.SpecialistExecutionModel.pipeline_stage_id == m.PipelineStageModel.id)
            .join(m.PipelineRunModel, m.PipelineStageModel.pipeline_run_id == m.PipelineRunModel.id)
            .join(m.DemandModel, m.PipelineRunModel.demand_id == m.DemandModel.id)
            .where(m.DemandModel.project_id == project_id, m.SpecialistExecutionModel.specialist_role_snapshot == "implementer")
        )
        if since is not None:
            stmt = stmt.where(m.SpecialistExecutionModel.started_at >= since)
        rows = self._s.execute(stmt).all()
        return [
            DecisionRecordView(
                demand_title=demand_title,
                decided_at=execution.finished_at or execution.started_at,
                specialist_role=_display_role(execution.specialist_key_snapshot),
                decision_type="specialist_analysis",
                summary=_analysis_summary(execution.raw_output) if execution.raw_output else (execution.error or "(no output)"),
                confidence=execution.confidence,
                playbook_snapshot_hash=execution.playbook_snapshot_hash,
                outcome=None,
            )
            for execution, demand_title in rows
        ]

    def _committee_verdict_records(self, project_id: int, since) -> list[DecisionRecordView]:
        stmt = (
            select(m.CommitteeDecisionModel, m.DemandModel.title)
            .join(m.PipelineRunModel, m.CommitteeDecisionModel.pipeline_run_id == m.PipelineRunModel.id)
            .join(m.DemandModel, m.PipelineRunModel.demand_id == m.DemandModel.id)
            .where(m.DemandModel.project_id == project_id)
        )
        if since is not None:
            stmt = stmt.where(m.CommitteeDecisionModel.created_at >= since)
        rows = self._s.execute(stmt).all()
        records = []
        for decision, demand_title in rows:
            for verdict in decision.individual_verdicts:
                records.append(
                    DecisionRecordView(
                        demand_title=demand_title,
                        decided_at=decision.created_at,
                        specialist_role=_display_role(verdict.get("specialist_key", "")),
                        decision_type="committee_verdict",
                        summary=verdict.get("justification") or verdict.get("findings") or "(no findings)",
                        confidence=verdict.get("confidence"),
                        playbook_snapshot_hash=None,  # committee prompts don't use playbook guidance today
                        outcome=verdict.get("status"),
                    )
                )
        return records

    def get_decision_trail(
        self, project_id: int, since=None, specialist_role: str | None = None
    ) -> list[DecisionRecordView]:
        records = self._specialist_analysis_records(project_id, since) + self._committee_verdict_records(project_id, since)
        if specialist_role:
            needle = specialist_role.lower()
            records = [r for r in records if needle in r.specialist_role.lower()]
        return sorted(records, key=lambda r: r.decided_at or datetime.min, reverse=True)

    def search_decisions(self, project_id: int, query: str) -> list[DecisionRecordView]:
        needle = query.lower()
        records = self._specialist_analysis_records(project_id, since=None) + self._committee_verdict_records(project_id, since=None)
        matched = [
            r
            for r in records
            if needle in r.summary.lower() or needle in r.demand_title.lower() or needle in r.specialist_role.lower()
        ]
        return sorted(matched, key=lambda r: r.decided_at or datetime.min, reverse=True)


def _deployment_step(raw: dict) -> DeploymentStepResult:
    return DeploymentStepResult(
        name=raw["name"],
        status=StageStatus(raw["status"]),
        started_at=datetime.fromisoformat(raw["started_at"]) if raw.get("started_at") else None,
        finished_at=datetime.fromisoformat(raw["finished_at"]) if raw.get("finished_at") else None,
        detail=raw.get("detail", ""),
        error=raw.get("error"),
    )


def _deployment_step_to_dict(step: DeploymentStepResult) -> dict:
    return {
        "name": step.name,
        "status": str(step.status),
        "started_at": step.started_at.isoformat() if step.started_at else None,
        "finished_at": step.finished_at.isoformat() if step.finished_at else None,
        "detail": step.detail,
        "error": step.error,
    }


def _deployment_run(row: m.DeploymentRunModel) -> DeploymentRun:
    return DeploymentRun(
        id=row.id,
        project_id=row.project_id,
        demand_id=row.demand_id,
        action=DeploymentAction(row.action),
        status=StageStatus(row.status),
        steps=[_deployment_step(s) for s in (row.steps_json or [])],
        backup_refs=row.backup_refs_json or {},
        targets=row.targets_json,
        reverted_by_run_id=row.reverted_by_run_id,
        started_at=row.started_at,
        finished_at=row.finished_at,
        error=row.error,
        created_at=row.created_at,
    )


class SqlDeploymentRepository:
    """Módulo de Implantação: unlike AuditRun/CommitteeDecision, a DeploymentRun row is mutated
    in place throughout its lifetime — `update_run` rewrites steps_json/backup_refs_json/status
    wholesale each time (deployment_service.run_deployment calls it once per completed step, the
    same per-step-commit visibility ADR-0001 already established for pipeline stages)."""

    def __init__(self, session: Session):
        self._s = session

    def create_run(self, run: DeploymentRun) -> DeploymentRun:
        row = m.DeploymentRunModel(
            project_id=run.project_id,
            demand_id=run.demand_id,
            action=str(run.action),
            status=str(run.status),
            steps_json=[_deployment_step_to_dict(s) for s in run.steps],
            backup_refs_json=run.backup_refs,
            targets_json=run.targets,
            reverted_by_run_id=run.reverted_by_run_id,
            started_at=run.started_at,
            finished_at=run.finished_at,
            error=run.error,
        )
        self._s.add(row)
        self._s.flush()
        return _deployment_run(row)

    def get_run(self, run_id: int) -> DeploymentRun | None:
        row = self._s.get(m.DeploymentRunModel, run_id)
        return _deployment_run(row) if row else None

    def list_runs_for_project(self, project_id: int) -> list[DeploymentRun]:
        rows = self._s.execute(
            select(m.DeploymentRunModel)
            .where(m.DeploymentRunModel.project_id == project_id)
            .order_by(m.DeploymentRunModel.created_at.desc())
        ).scalars().all()
        return [_deployment_run(r) for r in rows]

    def update_run(self, run: DeploymentRun) -> DeploymentRun:
        row = self._s.get(m.DeploymentRunModel, run.id)
        if row is None:
            raise ValueError(f"DeploymentRun {run.id} not found")
        row.status = str(run.status)
        row.steps_json = [_deployment_step_to_dict(s) for s in run.steps]
        row.backup_refs_json = run.backup_refs
        row.targets_json = run.targets
        row.reverted_by_run_id = run.reverted_by_run_id
        row.started_at = run.started_at
        row.finished_at = run.finished_at
        row.error = run.error
        self._s.flush()
        return _deployment_run(row)


def _code_access_log_entry(row: m.CodeAccessLogModel) -> CodeAccessLogEntry:
    return CodeAccessLogEntry(
        id=row.id,
        project_id=row.project_id,
        source=row.source,
        repository_path=row.repository_path,
        files_touched_count=row.files_touched_count,
        demand_id=row.demand_id,
        detail=row.detail,
        created_at=row.created_at,
    )


class SqlCodeAccessLogRepository:
    def __init__(self, session: Session):
        self._s = session

    def log(self, entry: CodeAccessLogEntry) -> CodeAccessLogEntry:
        row = m.CodeAccessLogModel(
            project_id=entry.project_id,
            source=str(entry.source),
            repository_path=entry.repository_path,
            files_touched_count=entry.files_touched_count,
            demand_id=entry.demand_id,
            detail=entry.detail,
        )
        self._s.add(row)
        self._s.flush()
        return _code_access_log_entry(row)

    def list_for_project(self, project_id: int) -> list[CodeAccessLogEntry]:
        rows = self._s.execute(
            select(m.CodeAccessLogModel)
            .where(m.CodeAccessLogModel.project_id == project_id)
            .order_by(m.CodeAccessLogModel.created_at.desc())
        ).scalars().all()
        return [_code_access_log_entry(r) for r in rows]


def _system_warning_entry(row: m.SystemWarningModel) -> SystemWarningEntry:
    return SystemWarningEntry(
        id=row.id,
        source=row.source,
        message=row.message,
        project_id=row.project_id,
        demand_id=row.demand_id,
        created_at=row.created_at,
    )


class SqlSystemWarningRepository:
    def __init__(self, session: Session):
        self._s = session

    def record(self, entry: SystemWarningEntry) -> SystemWarningEntry:
        row = m.SystemWarningModel(
            source=entry.source, message=entry.message, project_id=entry.project_id, demand_id=entry.demand_id,
        )
        self._s.add(row)
        self._s.flush()
        return _system_warning_entry(row)

    def list_recent(self, limit: int = 200) -> list[SystemWarningEntry]:
        rows = self._s.execute(
            select(m.SystemWarningModel).order_by(m.SystemWarningModel.created_at.desc()).limit(limit)
        ).scalars().all()
        return [_system_warning_entry(r) for r in rows]


def _demand_file_artifact(row: m.DemandFileArtifactModel) -> DemandFileArtifact:
    return DemandFileArtifact(
        id=row.id,
        demand_id=row.demand_id,
        file_path=row.file_path,
        source=row.source,
        content=row.content,
        written_at=row.written_at,
        created_at=row.created_at,
    )


class SqlDemandFileArtifactRepository:
    def __init__(self, session: Session):
        self._s = session

    def create(self, artifact: DemandFileArtifact) -> DemandFileArtifact:
        row = m.DemandFileArtifactModel(
            demand_id=artifact.demand_id,
            file_path=artifact.file_path,
            source=artifact.source,
            content=artifact.content,
            written_at=artifact.written_at,
        )
        self._s.add(row)
        self._s.flush()
        return _demand_file_artifact(row)

    def list_for_demand(self, demand_id: int) -> list[DemandFileArtifact]:
        rows = self._s.execute(
            select(m.DemandFileArtifactModel)
            .where(m.DemandFileArtifactModel.demand_id == demand_id)
            .order_by(m.DemandFileArtifactModel.id)
        ).scalars().all()
        return [_demand_file_artifact(r) for r in rows]

    def update_content(self, artifact_id: int, content: str) -> None:
        row = self._s.get(m.DemandFileArtifactModel, artifact_id)
        if row is None:
            return
        row.content = content
        self._s.flush()

    def mark_written(self, artifact_id: int, written_at) -> None:
        row = self._s.get(m.DemandFileArtifactModel, artifact_id)
        if row is None:
            return
        row.written_at = written_at
        self._s.flush()
