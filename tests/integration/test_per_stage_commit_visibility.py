"""Regression test for the per-stage-commit fix: a demand's earlier stages must become visible
to a SEPARATE database session while the pipeline is still mid-run — proving progress isn't
hidden behind one giant uncommitted transaction for the whole (potentially multi-minute,
multi-LLM-call) run. Before the fix, nothing committed until run_demand_pipeline returned, so a
concurrent dashboard read (or a concurrent demand's own pipeline) would see zero stages the
entire time and could stall behind the held write-lock."""

from __future__ import annotations

import uuid
from pathlib import Path

from psycortex.application.demand_service import ensure_project
from psycortex.application.pipeline_orchestrator import PipelineDependencies, run_demand_pipeline
from psycortex.config import get_settings
from psycortex.domain.config import ProjectRuntimeConfig
from psycortex.domain.entities import Demand, SpecialistDefinition
from psycortex.domain.enums import StageStatus, StageType
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import (
    SqlDemandRepository,
    SqlDocumentRepository,
    SqlKnowledgeRepository,
    SqlMentorRepository,
    SqlPlaybookSnapshotRepository,
    SqlPipelineRepository,
    SqlProjectRepository,
)
from psycortex.infrastructure.context.filesystem_context_engine import FilesystemContextEngine
from psycortex.infrastructure.docgen.engine import DocgenEngine
from tests.fakes import FakeGraphMemory

APPROVE_JSON = """```json
{"status": "aprovado", "findings": "OK", "risks": "", "recommendations": "", "justification": "Meets checklist."}
```"""

IMPLEMENTER_JSON = """```json
{"analysis": "Implemented.", "components_researched": [], "decision_candidate": null}
```"""


class SnapshottingAIProvider:
    """A stand-in AIProvider whose very first call opens an INDEPENDENT DB session (mimicking a
    concurrent dashboard request or a second demand's pipeline) and records what it can already
    see there, before the run under test has finished."""

    def __init__(self, demand_id_holder: dict):
        self._demand_id_holder = demand_id_holder
        self.first_call_seen_stage_types: list[str] | None = None
        self.first_call_seen_specialist_execution_status: str | None = None

    def complete(self, request: CompletionRequest) -> CompletionResult:
        if self.first_call_seen_stage_types is None:
            demand_id = self._demand_id_holder["demand_id"]
            with session_scope() as peek_session:
                pipelines = SqlPipelineRepository(peek_session)
                run = pipelines.get_run_by_demand(demand_id)
                stages = pipelines.list_stages(run.id) if run else []
                self.first_call_seen_stage_types = [s.stage_type for s in stages]
                specialist_execution_stage = next((s for s in stages if s.stage_type == StageType.SPECIALIST_EXECUTION), None)
                if specialist_execution_stage is not None:
                    self.first_call_seen_specialist_execution_status = str(specialist_execution_stage.status)

        text = IMPLEMENTER_JSON if "Software Engineer" in request.system_prompt else APPROVE_JSON
        return CompletionResult(text=text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def test_earlier_stages_are_visible_to_a_separate_session_before_the_run_finishes(tmp_path: Path):
    slug = f"visibility-test-{uuid.uuid4().hex[:8]}"
    demand_id_holder: dict = {}

    with session_scope() as session:
        projects = SqlProjectRepository(session)
        project = ensure_project(slug)
        specialists = [
            projects.upsert_specialist(
                SpecialistDefinition(
                    id=None, project_id=project.id, key="software-engineer", role="Software Engineer",
                    system_prompt_body="Implements the smallest change.", trigger_keywords=["implement", "add", "endpoint"],
                )
            ),
            projects.upsert_specialist(
                SpecialistDefinition(
                    id=None, project_id=project.id, key="code-reviewer", role="Code Reviewer",
                    system_prompt_body="Reviews PRs critically.", is_committee_eligible=True,
                )
            ),
        ]

        demands = SqlDemandRepository(session)
        demand = demands.create(Demand(id=None, project_id=project.id, title="Add input validation", description="Add input validation to the endpoint."))
        demand_id_holder["demand_id"] = demand.id

        provider = SnapshottingAIProvider(demand_id_holder)
        settings = get_settings()
        deps = PipelineDependencies(
            ai_provider=provider,
            pipeline_repo=SqlPipelineRepository(session),
            document_repo=SqlDocumentRepository(session),
            knowledge_repo=SqlKnowledgeRepository(session),
            mentor_repo=SqlMentorRepository(session),
            playbook_snapshot_repo=SqlPlaybookSnapshotRepository(session),
            commit=session.commit,
            docgen_engine=DocgenEngine(projects_root=settings.projects_root),
            context_engine=FilesystemContextEngine(),
            graph_memory=FakeGraphMemory(),
            projects_root=settings.projects_root,
            project_slug=slug,
            project_id=project.id,
            docs_output_dir=tmp_path,
        )
        config = ProjectRuntimeConfig(
            change_type_config={"code_change": {"keywords": ["implement", "add", "endpoint"], "specialists": ["code-reviewer"]}},
            fallback_specialist_key="software-engineer",
            committee_round_cap=2,
        )

        run_demand_pipeline(deps, demand, specialists, config)

    # By the time the FIRST specialist AIProvider call happened, intake and routing had already
    # completed and specialist_execution itself was already visible as RUNNING (ADR-0030: the
    # esteira must reflect the real current stage, not just completed ones) — proving progress
    # isn't hidden behind one giant transaction for the whole run.
    assert provider.first_call_seen_stage_types == [StageType.INTAKE, StageType.ROUTING, StageType.SPECIALIST_EXECUTION]
    assert provider.first_call_seen_specialist_execution_status == str(StageStatus.RUNNING)


class PerExecutionSnapshottingAIProvider:
    """Same idea as SnapshottingAIProvider above, but peeks on every call (not just the first) to
    prove each specialist's own execution becomes visible to a separate session as soon as IT
    finishes — never batched up for one commit at the very end of the whole round."""

    def __init__(self, demand_id_holder: dict):
        self._demand_id_holder = demand_id_holder
        self.seen_completed_execution_counts: list[int] = []

    def complete(self, request: CompletionRequest) -> CompletionResult:
        demand_id = self._demand_id_holder["demand_id"]
        with session_scope() as peek_session:
            pipelines = SqlPipelineRepository(peek_session)
            run = pipelines.get_run_by_demand(demand_id)
            executions = pipelines.list_executions_for_run(run.id) if run else []
            completed = [e for e in executions if e.status == StageStatus.COMPLETED]
            self.seen_completed_execution_counts.append(len(completed))

        text = IMPLEMENTER_JSON if "Software Engineer" in request.system_prompt else APPROVE_JSON
        return CompletionResult(text=text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def test_each_specialist_execution_is_visible_as_soon_as_it_finishes_not_batched(tmp_path: Path):
    """ADR-0030: two implementers in the same round — by the time the SECOND one's AIProvider
    call happens, the FIRST one's SpecialistExecution must already be visible (COMPLETED) to a
    separate session, proving execute_and_persist's per-call commit actually works, not just the
    per-stage one.

    Forces specialist_concurrency=1 (Plano de Saneamento M10, 2026-10-10): with the default
    concurrency of 2+, both implementers' AIProvider calls start together and this exact
    "second call sees the first already completed" ordering no longer holds — that's an expected
    consequence of running them concurrently, not a regression. Concurrency=1 still exercises
    execute_jobs_concurrently's real per-execution commit behavior (every execution finishes and
    commits individually, never batched into one end-of-round write), just strictly in order."""
    slug = f"visibility-test-{uuid.uuid4().hex[:8]}"
    demand_id_holder: dict = {}

    with session_scope() as session:
        projects = SqlProjectRepository(session)
        project = ensure_project(slug)
        specialists = [
            projects.upsert_specialist(
                SpecialistDefinition(
                    id=None, project_id=project.id, key="software-engineer", role="Software Engineer",
                    system_prompt_body="Implements the smallest change.", trigger_keywords=["implement", "add", "endpoint"],
                )
            ),
            projects.upsert_specialist(
                SpecialistDefinition(
                    id=None, project_id=project.id, key="database-engineer", role="Database Engineer",
                    system_prompt_body="Reviews schema changes.", trigger_keywords=["implement", "add", "endpoint"],
                )
            ),
        ]

        demands = SqlDemandRepository(session)
        demand = demands.create(Demand(id=None, project_id=project.id, title="Add input validation", description="Add input validation to the endpoint."))
        demand_id_holder["demand_id"] = demand.id

        provider = PerExecutionSnapshottingAIProvider(demand_id_holder)
        settings = get_settings()
        deps = PipelineDependencies(
            ai_provider=provider,
            pipeline_repo=SqlPipelineRepository(session),
            document_repo=SqlDocumentRepository(session),
            knowledge_repo=SqlKnowledgeRepository(session),
            mentor_repo=SqlMentorRepository(session),
            playbook_snapshot_repo=SqlPlaybookSnapshotRepository(session),
            commit=session.commit,
            docgen_engine=DocgenEngine(projects_root=settings.projects_root),
            context_engine=FilesystemContextEngine(),
            graph_memory=FakeGraphMemory(),
            projects_root=settings.projects_root,
            project_slug=slug,
            project_id=project.id,
            docs_output_dir=tmp_path,
            specialist_concurrency=1,
        )
        config = ProjectRuntimeConfig(
            change_type_config={"code_change": {"keywords": ["implement", "add", "endpoint"], "specialists": []}},
            fallback_specialist_key="software-engineer",
            committee_round_cap=2,
        )

        run_demand_pipeline(deps, demand, specialists, config)

    # First call (software-engineer or database-engineer, whichever routing picks first): no
    # earlier execution to see yet. Second call: the first one must already be visible, COMPLETED.
    assert provider.seen_completed_execution_counts[0] == 0
    assert provider.seen_completed_execution_counts[1] == 1
