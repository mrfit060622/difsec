"""Phase 3/4 acceptance check: intake -> routing -> specialist_execution -> committee ->
documentation, with the self-review exclusion rule, the round-cap circuit breaker, and a real
generated document (via the vendored docgen engine + the seeded 'default' project's own
committee_opinion.md.j2 template) — all using a fake AIProvider."""

from __future__ import annotations

import uuid
from pathlib import Path

import psycortex.application.pipeline_orchestrator as pipeline_orchestrator_module
from psycortex.application.demand_service import ensure_project
from psycortex.application.pipeline_orchestrator import PipelineDependencies, run_demand_pipeline
from psycortex.config import Settings, get_settings
from psycortex.domain.config import ProjectRuntimeConfig
from psycortex.domain.entities import Demand, SpecialistDefinition
from psycortex.domain.enums import DemandStatus, StageType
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

IMPLEMENTER_RESPONSE = """```json
{"analysis": "Added a Pydantic validator to the registration endpoint.",
 "components_researched": [{"name": "pydantic", "kind": "library", "reason": "request validation", "adopted_solution": "Added a validator model"}],
 "decision_candidate": null}
```"""

APPROVE_VERDICT = """```json
{"status": "aprovado", "findings": "Looks correct.", "risks": "", "recommendations": "", "justification": "Meets the checklist."}
```"""

REJECT_VERDICT = """```json
{"status": "necessita_ajustes", "findings": "Missing a test for the empty-body case.", "risks": "Untested edge case",
 "recommendations": "Add a test for empty request bodies", "justification": "Checklist requires edge-case coverage."}
```"""


class ScriptedAIProvider:
    """Returns canned responses keyed by specialist_key from request metadata, so we can
    deterministically script an implementer call followed by committee verdicts per round."""

    def __init__(self, responses_by_key: dict[str, list[str]]):
        self._responses_by_key = {k: list(v) for k, v in responses_by_key.items()}
        self.calls: list[tuple[str, str]] = []

    def complete(self, request: CompletionRequest) -> CompletionResult:
        key = request.metadata.get("specialist_key", "")
        self.calls.append((key, request.system_prompt[:40]))
        queue = self._responses_by_key.get(key, [APPROVE_VERDICT])
        text = queue.pop(0) if len(queue) > 1 else queue[0]
        return CompletionResult(text=text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def _seed_specialists_into_default(session) -> tuple[int, str, list[SpecialistDefinition]]:
    """Reuses the real 'default' project (seeded on disk under projects/default/) so the
    documentation stage's Jinja2 template lookup succeeds for real, not just resiliently."""
    project = ensure_project("default")
    projects = SqlProjectRepository(session)
    specs = {
        "software-engineer": SpecialistDefinition(
            id=None, project_id=project.id, key="software-engineer", role="Software Engineer",
            system_prompt_body="Implements the smallest change.", trigger_keywords=["implement", "add", "endpoint"],
        ),
        "code-reviewer": SpecialistDefinition(
            id=None, project_id=project.id, key="code-reviewer", role="Code Reviewer",
            system_prompt_body="Reviews PRs critically.", is_committee_eligible=True,
        ),
        "security-engineer": SpecialistDefinition(
            id=None, project_id=project.id, key="security-engineer", role="Security Engineer",
            system_prompt_body="Paranoid by default.", is_committee_eligible=True,
        ),
    }
    seeded = [projects.upsert_specialist(s) for s in specs.values()]
    return project.id, project.slug, seeded


def _base_config() -> ProjectRuntimeConfig:
    return ProjectRuntimeConfig(
        change_type_config={"code_change": {"keywords": ["implement", "add", "endpoint"], "specialists": ["code-reviewer", "security-engineer"]}},
        fallback_specialist_key="software-engineer",
        committee_round_cap=2,
    )


def _make_deps(session, provider, project_id: int, project_slug: str, docs_output_dir: Path) -> PipelineDependencies:
    settings = get_settings()
    return PipelineDependencies(
        ai_provider=provider,
        pipeline_repo=SqlPipelineRepository(session),
        document_repo=SqlDocumentRepository(session),
        knowledge_repo=SqlKnowledgeRepository(session),
        commit=session.commit,
        mentor_repo=SqlMentorRepository(session),
        playbook_snapshot_repo=SqlPlaybookSnapshotRepository(session),
        docgen_engine=DocgenEngine(projects_root=settings.projects_root),
        context_engine=FilesystemContextEngine(),
        graph_memory=FakeGraphMemory(),
        projects_root=settings.projects_root,
        project_slug=project_slug,
        project_id=project_id,
        docs_output_dir=docs_output_dir,
    )


def test_committee_excludes_implementer_approves_and_generates_document(tmp_path: Path):
    with session_scope() as session:
        project_id, project_slug, specialists = _seed_specialists_into_default(session)
        demands = SqlDemandRepository(session)
        demand = demands.create(
            Demand(id=None, project_id=project_id, title="Add input validation", description="Add input validation to the registration endpoint.")
        )

        provider = ScriptedAIProvider(
            {"software-engineer": [IMPLEMENTER_RESPONSE], "code-reviewer": [APPROVE_VERDICT], "security-engineer": [APPROVE_VERDICT]}
        )
        deps = _make_deps(session, provider, project_id, project_slug, tmp_path)
        pipelines = deps.pipeline_repo
        run = run_demand_pipeline(deps, demand, specialists, _base_config())

        stages = pipelines.list_stages(run.id)
        stage_types = [s.stage_type for s in stages]
        assert stage_types == [
            StageType.INTAKE,
            StageType.ROUTING,
            StageType.SPECIALIST_EXECUTION,
            StageType.COMMITTEE,
            StageType.DOCUMENTATION,
            StageType.KNOWLEDGE_REGISTRATION,
            StageType.MENTOR,
            StageType.COMPLETION,
        ]

        completion_stage = next(s for s in stages if s.stage_type == StageType.COMPLETION)
        assert completion_stage.status == "completed"

        doc_stage = next(s for s in stages if s.stage_type == StageType.DOCUMENTATION)
        assert doc_stage.status == "completed", doc_stage.error

        decisions = pipelines.list_committee_decisions(run.id)
        assert len(decisions) == 1
        decision = decisions[0]
        assert not decision.consolidated_verdict.blocks_approval

        # self-review exclusion: software-engineer implemented, so it must never sit on its own committee
        committee_keys = {v.specialist_key for v in decision.individual_verdicts}
        assert "software-engineer" not in committee_keys
        assert committee_keys == {"code-reviewer", "security-engineer"}

        documents = deps.document_repo.list_documents_for_demand(demand.id)
        assert {d.doc_type for d in documents} == {"committee_opinion", "daily_study"}
        committee_doc = next(d for d in documents if d.doc_type == "committee_opinion")
        assert "html" in committee_doc.rendered_formats
        assert Path(committee_doc.rendered_formats["html"]).exists()
        html_text = Path(committee_doc.rendered_formats["html"]).read_text(encoding="utf-8")
        assert "Add input validation" in html_text


def test_committee_verdict_with_recommendations_marks_needs_human_review(tmp_path: Path):
    """ADR-0026: a verdict with recommendations (necessita_ajustes/reprovado/
    aprovado_com_recomendacoes) stops the pipeline for a human pausar/aprovar/reprovar decision
    after round 1 — it no longer auto-retries the Committee up to a round cap."""
    with session_scope() as session:
        project_id, project_slug, specialists = _seed_specialists_into_default(session)
        demands = SqlDemandRepository(session)
        demand = demands.create(
            Demand(id=None, project_id=project_id, title="Add input validation", description="Add input validation to the registration endpoint.")
        )

        provider = ScriptedAIProvider(
            {
                "software-engineer": [IMPLEMENTER_RESPONSE],
                "code-reviewer": [REJECT_VERDICT],
                "security-engineer": [APPROVE_VERDICT],
            }
        )
        deps = _make_deps(session, provider, project_id, project_slug, tmp_path)
        pipelines = deps.pipeline_repo
        run = run_demand_pipeline(deps, demand, specialists, _base_config())

        decisions = pipelines.list_committee_decisions(run.id)
        assert len(decisions) == 1
        assert decisions[0].consolidated_verdict.has_recommendations

        exec_stages = [s for s in pipelines.list_stages(run.id) if s.stage_type == StageType.SPECIALIST_EXECUTION]
        assert len(exec_stages) == 1  # stops after round 1, never auto-retries

        # human-review path returns before the documentation stage — never a partial/incomplete doc
        doc_stages = [s for s in pipelines.list_stages(run.id) if s.stage_type == StageType.DOCUMENTATION]
        assert doc_stages == []

        from psycortex.infrastructure.db import models as m

        run_row = session.get(m.PipelineRunModel, run.id)
        assert run_row.status == str(DemandStatus.NEEDS_HUMAN_REVIEW)


def test_committee_verdict_aprovado_com_recomendacoes_also_marks_needs_human_review(tmp_path: Path):
    """aprovado_com_recomendacoes doesn't block approval, but it does carry a recommendation — a
    human still gets a pausar/aprovar/reprovar decision instead of the demand auto-completing and
    the recommendation being easy to miss inside the generated document alone (ADR-0026)."""
    with session_scope() as session:
        project_id, project_slug, specialists = _seed_specialists_into_default(session)
        demands = SqlDemandRepository(session)
        demand = demands.create(
            Demand(id=None, project_id=project_id, title="Add input validation", description="Add input validation to the registration endpoint.")
        )
        recommend_verdict = """```json
{"status": "aprovado_com_recomendacoes", "findings": "Fine overall.", "risks": "", "recommendations": "Consider adding a docstring.", "justification": "Minor polish only."}
```"""
        provider = ScriptedAIProvider(
            {
                "software-engineer": [IMPLEMENTER_RESPONSE],
                "code-reviewer": [recommend_verdict],
                "security-engineer": [APPROVE_VERDICT],
            }
        )
        deps = _make_deps(session, provider, project_id, project_slug, tmp_path)
        run = run_demand_pipeline(deps, demand, specialists, _base_config())

        from psycortex.infrastructure.db import models as m

        run_row = session.get(m.PipelineRunModel, run.id)
        assert run_row.status == str(DemandStatus.NEEDS_HUMAN_REVIEW)


TRIAGE_KEEP_CODE_REVIEWER_ONLY = """```json
{"keep_specialist_keys": ["code-reviewer"]}
```"""


def _seed_specialists_with_mandatory_and_discretionary_committee(session) -> tuple[int, str, list[SpecialistDefinition]]:
    """AI cost-orchestration Etapa D (ADR-0020): security-engineer joins via
    always_include_in_committee_for (the mandatory floor triage must never touch); code-reviewer
    and chief-architect join only via committee_convocation's specialists list (discretionary,
    triageable)."""
    project = ensure_project("default")
    projects = SqlProjectRepository(session)
    specs = {
        "software-engineer": SpecialistDefinition(
            id=None, project_id=project.id, key="software-engineer", role="Software Engineer",
            system_prompt_body="Implements the smallest change.", trigger_keywords=["implement", "add", "endpoint"],
        ),
        "security-engineer": SpecialistDefinition(
            id=None, project_id=project.id, key="security-engineer", role="Security Engineer",
            system_prompt_body="Paranoid by default.", is_committee_eligible=True,
            always_include_in_committee_for=["code_change"],
        ),
        "code-reviewer": SpecialistDefinition(
            id=None, project_id=project.id, key="code-reviewer", role="Code Reviewer",
            system_prompt_body="Reviews PRs critically.", is_committee_eligible=True,
        ),
        "chief-architect": SpecialistDefinition(
            id=None, project_id=project.id, key="chief-architect", role="Chief Architect",
            system_prompt_body="Holds the macro view.", is_committee_eligible=True,
        ),
    }
    seeded = [projects.upsert_specialist(s) for s in specs.values()]
    return project.id, project.slug, seeded


def test_committee_selective_triage_disabled_by_default_convenes_full_roster(tmp_path: Path):
    """No flag override here — proves the feature is genuinely off by default, byte-identical to
    pre-Etapa-D behavior, without relying on Settings' own default value alone."""
    with session_scope() as session:
        project_id, project_slug, specialists = _seed_specialists_with_mandatory_and_discretionary_committee(session)
        demands = SqlDemandRepository(session)
        demand = demands.create(
            Demand(id=None, project_id=project_id, title="Add input validation", description="Add input validation to the registration endpoint.")
        )
        config = ProjectRuntimeConfig(
            change_type_config={"code_change": {"keywords": ["implement", "add", "endpoint"], "specialists": ["code-reviewer", "chief-architect"]}},
            fallback_specialist_key="software-engineer",
            committee_round_cap=2,
        )
        provider = ScriptedAIProvider(
            {
                "software-engineer": [IMPLEMENTER_RESPONSE],
                "security-engineer": [APPROVE_VERDICT],
                "code-reviewer": [APPROVE_VERDICT],
                "chief-architect": [APPROVE_VERDICT],
            }
        )
        deps = _make_deps(session, provider, project_id, project_slug, tmp_path)
        run = run_demand_pipeline(deps, demand, specialists, config)

        decision = deps.pipeline_repo.list_committee_decisions(run.id)[0]
        committee_keys = {v.specialist_key for v in decision.individual_verdicts}
        assert committee_keys == {"security-engineer", "code-reviewer", "chief-architect"}
        assert "committee-triage" not in [key for key, _ in provider.calls]


def test_committee_selective_triage_enabled_narrows_discretionary_roster_never_the_mandatory_floor(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(pipeline_orchestrator_module, "get_settings", lambda: Settings(committee_selective_triage_enabled=True))

    with session_scope() as session:
        project_id, project_slug, specialists = _seed_specialists_with_mandatory_and_discretionary_committee(session)
        demands = SqlDemandRepository(session)
        demand = demands.create(
            Demand(id=None, project_id=project_id, title="Add input validation", description="Add input validation to the registration endpoint.")
        )
        config = ProjectRuntimeConfig(
            change_type_config={"code_change": {"keywords": ["implement", "add", "endpoint"], "specialists": ["code-reviewer", "chief-architect"]}},
            fallback_specialist_key="software-engineer",
            committee_round_cap=2,
        )
        provider = ScriptedAIProvider(
            {
                "software-engineer": [IMPLEMENTER_RESPONSE],
                "security-engineer": [APPROVE_VERDICT],
                "code-reviewer": [APPROVE_VERDICT],
                "committee-triage": [TRIAGE_KEEP_CODE_REVIEWER_ONLY],
                # deliberately no "chief-architect" entry — if triage failed to drop it, the
                # ScriptedAIProvider default (APPROVE_VERDICT) would silently mask that bug, so
                # the real assertion below (provider.calls) is what actually proves it was skipped.
            }
        )
        deps = _make_deps(session, provider, project_id, project_slug, tmp_path)
        run = run_demand_pipeline(deps, demand, specialists, config)

        decision = deps.pipeline_repo.list_committee_decisions(run.id)[0]
        committee_keys = {v.specialist_key for v in decision.individual_verdicts}
        # security-engineer: mandatory floor, always kept. code-reviewer: kept by triage.
        # chief-architect: discretionary, dropped by triage — never even called.
        assert committee_keys == {"security-engineer", "code-reviewer"}

        called_keys = [key for key, _ in provider.calls]
        assert "committee-triage" in called_keys
        assert "chief-architect" not in called_keys


BLOCKED_IMPLEMENTER_RESPONSE = """```json
{"analysis": "This demand has no functional description and I have no repository access to see the current endpoint.",
 "components_researched": [], "decision_candidate": null,
 "blocked": true, "blocked_reason": "Preciso da descrição funcional do que deve mudar e acesso ao código atual do endpoint."}
```"""


def test_all_implementers_blocked_skips_committee_and_marks_needs_more_info(tmp_path: Path):
    """User-reported problem: an implementer that correctly declines to guess (no functional
    description, no repository access) must never let the demand auto-complete via a content-free
    unanimous "sem_impacto" Committee verdict — see domain/enums.py:DemandStatus.NEEDS_MORE_INFO."""
    with session_scope() as session:
        project_id, project_slug, specialists = _seed_specialists_into_default(session)
        demands = SqlDemandRepository(session)
        demand = demands.create(Demand(id=None, project_id=project_id, title="Ajuste Endpoint Cria conta", description="Melhoria."))

        provider = ScriptedAIProvider({"software-engineer": [BLOCKED_IMPLEMENTER_RESPONSE]})
        deps = _make_deps(session, provider, project_id, project_slug, tmp_path)
        pipelines = deps.pipeline_repo
        run = run_demand_pipeline(deps, demand, specialists, _base_config())

        # No Committee stage at all — nothing to review, never a unanimous no-op verdict.
        stage_types = [s.stage_type for s in pipelines.list_stages(run.id)]
        assert stage_types == [StageType.INTAKE, StageType.ROUTING, StageType.SPECIALIST_EXECUTION]
        assert pipelines.list_committee_decisions(run.id) == []

        exec_stage = next(s for s in pipelines.list_stages(run.id) if s.stage_type == StageType.SPECIALIST_EXECUTION)
        assert exec_stage.output_json["all_implementers_blocked"] is True
        assert "Preciso da descrição funcional" in exec_stage.output_json["blocked_reasons"][0]

        executions = pipelines.list_executions(exec_stage.id)
        assert executions[0].blocked is True
        assert "acesso ao código atual do endpoint" in executions[0].blocked_reason

        from psycortex.infrastructure.db import models as m

        run_row = session.get(m.PipelineRunModel, run.id)
        assert run_row.status == str(DemandStatus.NEEDS_MORE_INFO)


def test_unblocked_implementer_still_convenes_committee(tmp_path: Path):
    """Regression check: an ordinary round (the implementer completed and never reported
    `blocked`) must be entirely unaffected by the new gate — real work happened, so the Committee
    still convenes and the demand can still reach DemandStatus.COMPLETED normally."""
    with session_scope() as session:
        project_id, project_slug, specialists = _seed_specialists_into_default(session)
        demands = SqlDemandRepository(session)
        demand = demands.create(
            Demand(id=None, project_id=project_id, title="Add input validation", description="Add input validation to the registration endpoint.")
        )

        provider = ScriptedAIProvider(
            {"software-engineer": [IMPLEMENTER_RESPONSE], "code-reviewer": [APPROVE_VERDICT], "security-engineer": [APPROVE_VERDICT]}
        )
        deps = _make_deps(session, provider, project_id, project_slug, tmp_path)
        pipelines = deps.pipeline_repo
        run = run_demand_pipeline(deps, demand, specialists, _base_config())

        assert pipelines.list_committee_decisions(run.id) != []
        from psycortex.infrastructure.db import models as m

        run_row = session.get(m.PipelineRunModel, run.id)
        assert run_row.status == str(DemandStatus.COMPLETED)
