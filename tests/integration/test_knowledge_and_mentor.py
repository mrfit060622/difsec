"""Phase 5 acceptance check: knowledge_registration extracts researched components/technical
decisions from specialist outputs, and the mentor stage produces exactly one learning entry plus
new graph edges — and keeps producing that entry even when an earlier/sibling stage fails."""

from __future__ import annotations

import uuid
from pathlib import Path

from psycortex.application.demand_service import ensure_project
from psycortex.application.pipeline_orchestrator import PipelineDependencies, run_demand_pipeline
from psycortex.config import get_settings
from psycortex.domain.config import ProjectRuntimeConfig
from psycortex.domain.entities import Demand, Project, SpecialistDefinition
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

IMPLEMENTER_WITH_DECISION = """```json
{"analysis": "Added a Pydantic validator and switched from raw dict parsing to a typed model.",
 "components_researched": [{"name": "pydantic", "kind": "library", "reason": "request validation", "adopted_solution": "Added a validator model"}],
 "decision_candidate": {"title": "Adopt Pydantic for request validation", "context": "Multiple endpoints parse request bodies by hand.",
   "decision": "Standardize on Pydantic models for all request validation.",
   "alternatives_considered": ["marshmallow", "hand-written validation"], "consequences": "New dependency, but removes repeated boilerplate.",
   "meets_adr_criteria": true}}
```"""

APPROVE_VERDICT = """```json
{"status": "aprovado", "findings": "OK", "risks": "", "recommendations": "", "justification": "Meets checklist."}
```"""


class ScriptedAIProvider:
    def __init__(self, responses_by_key: dict[str, str], mentor_response: str):
        self._responses_by_key = responses_by_key
        self._mentor_response = mentor_response
        self.requests: list[CompletionRequest] = []

    def complete(self, request: CompletionRequest) -> CompletionResult:
        self.requests.append(request)
        key = request.metadata.get("specialist_key", "")
        if key == "technical-mentor":
            text = self._mentor_response
        else:
            text = self._responses_by_key.get(key, APPROVE_VERDICT)
        return CompletionResult(text=text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


MENTOR_RESPONSE = """```json
{"theme": "Typed request validation vs. hand-rolled parsing", "level": 1, "selection_criterion": "critical_concept",
 "study_markdown": "Typed validators centralize input constraints in one declarative place instead of scattering checks across handlers.",
 "new_graph_edges": [{"from": "Add input validation", "to": "Typed request validation vs. hand-rolled parsing", "label": "arose while delivering this demand"}]}
```"""


def _seed(session, slug: str) -> tuple[Project, list[SpecialistDefinition]]:
    projects = SqlProjectRepository(session)
    project = projects.create(Project(id=None, slug=slug, name="Test"))
    specs = [
        SpecialistDefinition(
            id=None, project_id=project.id, key="software-engineer", role="Software Engineer",
            system_prompt_body="Implements the smallest change.", trigger_keywords=["implement", "add", "endpoint"],
        ),
        SpecialistDefinition(
            id=None, project_id=project.id, key="code-reviewer", role="Code Reviewer",
            system_prompt_body="Reviews PRs critically.", is_committee_eligible=True,
        ),
    ]
    seeded = [projects.upsert_specialist(s) for s in specs]
    return project, seeded


def _config() -> ProjectRuntimeConfig:
    return ProjectRuntimeConfig(
        change_type_config={"code_change": {"keywords": ["implement", "add", "endpoint"], "specialists": ["code-reviewer"]}},
        fallback_specialist_key="software-engineer",
        committee_round_cap=2,
    )


def test_knowledge_and_mentor_stages_populate_expected_rows_on_default_project(tmp_path: Path):
    """Uses the real 'default' project (has committee_opinion.md.j2 + daily_study.md.j2 templates
    on disk) so both documentation calls succeed and every stage completes cleanly."""
    with session_scope() as session:
        project = ensure_project("default")
        projects = SqlProjectRepository(session)
        specs = [
            SpecialistDefinition(
                id=None, project_id=project.id, key="software-engineer", role="Software Engineer",
                system_prompt_body="Implements the smallest change.", trigger_keywords=["implement", "add", "endpoint"],
            ),
            SpecialistDefinition(
                id=None, project_id=project.id, key="code-reviewer", role="Code Reviewer",
                system_prompt_body="Reviews PRs critically.", is_committee_eligible=True,
            ),
        ]
        specialists = [projects.upsert_specialist(s) for s in specs]

        demands = SqlDemandRepository(session)
        demand = demands.create(Demand(id=None, project_id=project.id, title="Add input validation", description="Add input validation to the registration endpoint."))

        provider = ScriptedAIProvider({"software-engineer": IMPLEMENTER_WITH_DECISION, "code-reviewer": APPROVE_VERDICT}, MENTOR_RESPONSE)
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
            project_slug=project.slug,
            project_id=project.id,
            docs_output_dir=tmp_path,
        )

        run = run_demand_pipeline(deps, demand, specialists, _config())

        pipelines = deps.pipeline_repo
        stages = {s.stage_type: s for s in pipelines.list_stages(run.id)}
        assert stages[StageType.KNOWLEDGE_REGISTRATION].status == StageStatus.COMPLETED
        assert stages[StageType.MENTOR].status == StageStatus.COMPLETED
        assert stages[StageType.MENTOR].error is None

        components = deps.knowledge_repo.list_components_for_demand(demand.id)
        assert len(components) == 1
        assert components[0].name == "pydantic"

        decisions = deps.knowledge_repo.list_technical_decisions_for_demand(demand.id)
        assert len(decisions) == 1
        assert decisions[0].is_adr is True

        learning = deps.mentor_repo.list_learning_history(project.id)
        this_demand_entries = [e for e in learning if e.source_demand_id == demand.id]
        assert len(this_demand_entries) == 1
        assert this_demand_entries[0].theme == "Typed request validation vs. hand-rolled parsing"

        facts = deps.graph_memory.get_recent_facts(project.id)
        assert any("Typed request validation vs. hand-rolled parsing" in fact.target_name for fact in facts)

        documents = deps.document_repo.list_documents_for_demand(demand.id)
        doc_types = {d.doc_type for d in documents}
        assert "committee_opinion" in doc_types
        assert "daily_study" in doc_types


def test_mentor_stage_uses_the_configured_mentor_max_tokens(tmp_path: Path):
    """Secret-hardening / cost-safety pass (2026-08-26): run_mentor_stage must actually thread its
    own _MENTOR_MAX_TOKENS=8192 through to the CompletionRequest — not just declare the constant
    and leave execute_and_persist's generic 4096 default in effect."""
    with session_scope() as session:
        project = ensure_project("default")
        projects = SqlProjectRepository(session)
        specs = [
            SpecialistDefinition(
                id=None, project_id=project.id, key="software-engineer", role="Software Engineer",
                system_prompt_body="Implements the smallest change.", trigger_keywords=["implement", "add", "endpoint"],
            ),
            SpecialistDefinition(
                id=None, project_id=project.id, key="code-reviewer", role="Code Reviewer",
                system_prompt_body="Reviews PRs critically.", is_committee_eligible=True,
            ),
        ]
        specialists = [projects.upsert_specialist(s) for s in specs]

        demand = SqlDemandRepository(session).create(
            Demand(id=None, project_id=project.id, title="Add input validation", description="Add input validation to the registration endpoint.")
        )

        provider = ScriptedAIProvider({"software-engineer": IMPLEMENTER_WITH_DECISION, "code-reviewer": APPROVE_VERDICT}, MENTOR_RESPONSE)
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
            project_slug=project.slug,
            project_id=project.id,
            docs_output_dir=tmp_path,
        )

        run_demand_pipeline(deps, demand, specialists, _config())

        mentor_requests = [r for r in provider.requests if r.metadata.get("specialist_key") == "technical-mentor"]
        assert len(mentor_requests) == 1
        assert mentor_requests[0].max_tokens == 8192


def test_mentor_still_produces_learning_entry_when_documentation_stage_fails(tmp_path: Path):
    """Uses a project slug with no projects/<slug>/ directory on disk, so both document-rendering
    calls raise TemplateNotFound — the mentor's learning entry must still be persisted."""
    slug = f"nonexistent-project-{uuid.uuid4().hex[:8]}"
    with session_scope() as session:
        project, specialists = _seed(session, slug)
        demands = SqlDemandRepository(session)
        demand = demands.create(Demand(id=None, project_id=project.id, title="Add input validation", description="Add input validation to the registration endpoint."))

        provider = ScriptedAIProvider({"software-engineer": IMPLEMENTER_WITH_DECISION, "code-reviewer": APPROVE_VERDICT}, MENTOR_RESPONSE)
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

        run = run_demand_pipeline(deps, demand, specialists, _config())

        pipelines = deps.pipeline_repo
        stages = {s.stage_type: s for s in pipelines.list_stages(run.id)}
        assert stages[StageType.DOCUMENTATION].status == StageStatus.FAILED

        # Mentor's core mandate (persist exactly one learning entry) still happened, even though
        # its own document-rendering call also failed for the same reason.
        assert stages[StageType.MENTOR].status == StageStatus.COMPLETED
        assert stages[StageType.MENTOR].error is not None

        learning = deps.mentor_repo.list_learning_history(project.id)
        this_demand_entries = [e for e in learning if e.source_demand_id == demand.id]
        assert len(this_demand_entries) == 1

        from psycortex.infrastructure.db import models as m
        from psycortex.domain.enums import DemandStatus

        run_row = session.get(m.PipelineRunModel, run.id)
        assert run_row.status == str(DemandStatus.COMPLETED)
