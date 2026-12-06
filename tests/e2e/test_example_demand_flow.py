"""Phase 7 acceptance check: the concrete example demand, run through the REAL seeded 'default'
project (all 12 generic specialists, real routing.yaml/committee_convocation.yaml/playbooks/skills
content — nothing manually constructed for this test), using a scripted stand-in AIProvider since
no live ANTHROPIC_API_KEY is available in this environment. This proves the full generic content
set actually drives correct routing, self-review exclusion, and every downstream stage — the only
thing not exercised here is the real Anthropic API call itself (see scripts/submit_example_demand.py
for that, once a real key is configured).
"""

from __future__ import annotations

from pathlib import Path

from psycortex.application.demand_service import create_demand, ensure_project, get_demand_trace
from psycortex.application.pipeline_orchestrator import PipelineDependencies, run_demand_pipeline
from psycortex.config import get_settings
from psycortex.domain.enums import StageStatus, StageType
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.config_loader import build_runtime_config, seed_specialists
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

EXAMPLE_TITLE = "Add input validation to the user registration endpoint"
EXAMPLE_DESCRIPTION = (
    "The user registration endpoint currently accepts request bodies without validating field "
    "types or required fields, which lets malformed data reach the database layer. Add proper "
    "input validation to the endpoint, review the change, and document what changed."
)

IMPLEMENTER_JSON = """```json
{"analysis": "Added a typed validator ahead of the registration handler.",
 "components_researched": [{"name": "pydantic", "kind": "library", "reason": "typed request validation", "adopted_solution": "Validator model added to the endpoint"}],
 "decision_candidate": null}
```"""

APPROVE_JSON = """```json
{"status": "aprovado", "findings": "No blocking issues found.", "risks": "", "recommendations": "", "justification": "Meets the project's own checklist."}
```"""

MENTOR_JSON = """```json
{"theme": "Centralizing input validation at the boundary", "level": 1, "selection_criterion": "critical_concept",
 "study_markdown": "Validating at the boundary (endpoint/handler entry) keeps downstream code free of defensive re-checks.",
 "new_graph_edges": [{"from": "Add input validation to the user registration endpoint", "to": "Centralizing input validation at the boundary", "label": "arose while delivering this demand"}]}
```"""


class GenericScriptedAIProvider:
    """Distinguishes stage by prompt shape (mentor / committee / specialist), not by a hardcoded
    specialist key list — so it works uniformly across however many of the 12 real specialists
    routing actually selects, without the test needing to enumerate them."""

    def __init__(self):
        self.calls: list[str] = []

    def complete(self, request: CompletionRequest) -> CompletionResult:
        self.calls.append(request.metadata.get("specialist_key", ""))
        if "Technical Mentor" in request.system_prompt:
            text = MENTOR_JSON
        elif "Technical Committee" in request.system_prompt:
            text = APPROVE_JSON
        else:
            text = IMPLEMENTER_JSON
        return CompletionResult(text=text, model="scripted-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def test_example_demand_runs_end_to_end_on_real_seeded_default_project(tmp_path: Path, monkeypatch):
    settings = get_settings()
    graph_memory = FakeGraphMemory()
    # get_demand_trace() (called at the very end) reads via the container singleton, not `deps`
    # below — keep both pointed at the same fake so the trace reflects what the pipeline wrote.
    monkeypatch.setattr("psycortex.application.demand_service.get_graph_memory", lambda: graph_memory)

    with session_scope() as session:
        project = ensure_project("default")
        projects = SqlProjectRepository(session)
        specialists = seed_specialists(projects, settings.projects_root, "default", project.id)
        assert len(specialists) == 14, "expected all 14 generic specialists seeded from projects/default/specialists/"

    demand = create_demand("default", EXAMPLE_TITLE, EXAMPLE_DESCRIPTION, submitted_by="test_example_demand_flow")

    with session_scope() as session:
        projects = SqlProjectRepository(session)
        config = build_runtime_config(settings.projects_root, "default", settings.committee_round_cap)
        provider = GenericScriptedAIProvider()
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
            graph_memory=graph_memory,
            projects_root=settings.projects_root,
            project_slug="default",
            project_id=project.id,
            docs_output_dir=tmp_path,
        )
        demand_row = SqlDemandRepository(session).get(demand.id)
        all_specialists = projects.list_specialists(project.id)

        run = run_demand_pipeline(deps, demand_row, all_specialists, config)

        pipelines = deps.pipeline_repo
        stages = {s.stage_type: s for s in pipelines.list_stages(run.id)}

        # --- routing: real trigger_keywords must select exactly this specific, expected subset ---
        routing_output = stages[StageType.ROUTING].output_json
        # "database" is matched too, via "...malformed data reach the database layer" in the
        # demand text — a genuine, if incidental, keyword hit, not a bug in the routing table.
        expected_implementers = {"software-engineer", "code-reviewer", "documentation-architect", "database-engineer"}
        assert set(routing_output["selected_specialist_keys"]) == expected_implementers

        # --- specialist_execution: one execution per selected specialist, real prompt/output ---
        executions = pipelines.list_executions_for_run(run.id)
        exec_by_key = {e.specialist_key_snapshot: e for e in executions if e.specialist_role_snapshot == "implementer"}
        assert set(exec_by_key) == expected_implementers
        for execution in exec_by_key.values():
            assert execution.status == StageStatus.COMPLETED
            assert execution.prompt_sent != ""
            assert execution.raw_output != ""

        # --- committee: real change-type matching + real self-review exclusion ---
        decisions = pipelines.list_committee_decisions(run.id)
        assert len(decisions) == 1
        decision = decisions[0]
        # "database_change" matches too, same "...malformed data reach the database layer" hit
        # that already pulled database-engineer into the implementer round above — it does NOT
        # put database-engineer on the committee here: this isn't a git-diff review, so none of
        # the matched change_types carries `ignore_self_review`, and database-engineer genuinely
        # was this demand's own implementer for that angle (see committee_service.convene_roster).
        assert set(decision.change_types) == {"code_change", "documentation_change", "database_change"}
        committee_keys = {v.specialist_key for v in decision.individual_verdicts}
        # code-reviewer, documentation-architect and database-engineer were implementers — excluded
        assert committee_keys.isdisjoint(expected_implementers)
        # compliance-engineer joins via always_include_in_committee_for=["code_change"], same
        # mechanism security-engineer already uses — neither depends on compliance keywords
        # being present in this specific demand's text.
        assert committee_keys == {"security-engineer", "chief-architect", "qa-engineer", "compliance-engineer"}
        assert not decision.consolidated_verdict.blocks_approval

        # --- documentation ---
        assert stages[StageType.DOCUMENTATION].status == StageStatus.COMPLETED
        documents = deps.document_repo.list_documents_for_demand(demand.id)
        assert {d.doc_type for d in documents} == {"committee_opinion", "daily_study"}
        for document in documents:
            assert "html" in document.rendered_formats
            assert Path(document.rendered_formats["html"]).exists()

        # --- knowledge_registration ---
        assert stages[StageType.KNOWLEDGE_REGISTRATION].status == StageStatus.COMPLETED
        components = deps.knowledge_repo.list_components_for_demand(demand.id)
        assert any(c.name == "pydantic" for c in components)

        # --- mentor: exactly one learning entry, never blocking ---
        assert stages[StageType.MENTOR].status == StageStatus.COMPLETED
        learning = deps.mentor_repo.list_learning_history(project.id)
        this_demand_entries = [e for e in learning if e.source_demand_id == demand.id]
        assert len(this_demand_entries) == 1
        assert this_demand_entries[0].theme == "Centralizing input validation at the boundary"

        facts = deps.graph_memory.get_recent_facts(project.id)
        assert any("Centralizing input validation at the boundary" in fact.target_name for fact in facts)

        # --- completion ---
        from psycortex.domain.enums import DemandStatus
        from psycortex.infrastructure.db import models as m

        run_row = session.get(m.PipelineRunModel, run.id)
        assert run_row.status == str(DemandStatus.COMPLETED)

    trace = get_demand_trace(demand.id, project.id)
    assert trace["demand"].id == demand.id
