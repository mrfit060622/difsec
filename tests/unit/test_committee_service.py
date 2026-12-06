"""Módulo legacy-app follow-up (2026-08-22): determine_change_types' fallback for a project with
only one change_type defined must not blindly convene that type's full Committee roster for every
demand — but the "default" project's own fallback (falls back to "code_change") must stay exactly
as it was."""

from __future__ import annotations

import uuid

from psycortex.application.committee_service import convene, determine_change_types
from psycortex.domain.entities import Demand, PipelineRun, PipelineStage, Project, SpecialistDefinition
from psycortex.domain.enums import StageType
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlDemandRepository, SqlPipelineRepository, SqlProjectRepository

_DEMAND_MATCHING_NOTHING = Demand(id=1, project_id=1, title="Reset my password", description="How do I reset my password?")
_DEMAND_MATCHING_CODE_CHANGE = Demand(id=2, project_id=1, title="Add validation", description="Add input validation to the endpoint.")


def test_keyword_match_returned_regardless_of_config_shape():
    config = {"legacy_app_diagnosis": {"keywords": ["legacy", "legado"], "specialists": ["x"]}}
    demand = Demand(id=3, project_id=1, title="Legacy race condition", description="A legacy static constructor race.")
    assert determine_change_types(demand, config) == ["legacy_app_diagnosis"]


def test_default_project_shape_falls_back_to_code_change_unchanged():
    """projects/default/committee_convocation.yaml's actual shape: multiple change_types,
    including "code_change" — must be completely unaffected by the legacy-app fix below."""
    config = {
        "code_change": {"keywords": ["implement", "fix"], "specialists": ["code-reviewer"]},
        "documentation_change": {"keywords": ["docs"], "specialists": ["documentation-architect"]},
    }
    assert determine_change_types(_DEMAND_MATCHING_NOTHING, config) == ["code_change"]
    assert determine_change_types(_DEMAND_MATCHING_CODE_CHANGE, config) == ["code_change"]


def test_single_change_type_project_with_no_keyword_match_returns_empty_not_the_sole_type():
    """AI-cost-adjacent risk this fix closes: without it, an unrelated demand submitted to a
    single-change-type project (legacy-app's real shape) would still convene that type's full
    roster — real specialist calls for a demand with no textual relation to it at all."""
    config = {"legacy_app_diagnosis": {"keywords": ["legacy", "legado", "bureau"], "specialists": ["especialista-dotnet-legado"]}}
    assert determine_change_types(_DEMAND_MATCHING_NOTHING, config) == []


def test_single_change_type_project_with_keyword_match_still_returns_it():
    config = {"legacy_app_diagnosis": {"keywords": ["legacy", "legado", "bureau"], "specialists": ["especialista-dotnet-legado"]}}
    demand = Demand(id=4, project_id=1, title="Legacy bureau integration bug", description="A legacy bureau integration bug.")
    assert determine_change_types(demand, config) == ["legacy_app_diagnosis"]


def test_multiple_non_code_change_types_and_no_match_keeps_old_arbitrary_first_behavior():
    """Deliberately scoped out of the fix — a project with several change_types, none named
    "code_change", isn't the shape this fix targets; unchanged from before."""
    config = {
        "legacy_app_diagnosis": {"keywords": ["legacy"], "specialists": ["a"]},
        "risk_review": {"keywords": ["risk"], "specialists": ["b"]},
    }
    assert determine_change_types(_DEMAND_MATCHING_NOTHING, config) == list(config)[:1]


class _CapturingAIProvider:
    def __init__(self, text: str):
        self._text = text
        self.requests: list[CompletionRequest] = []

    def complete(self, request: CompletionRequest) -> CompletionResult:
        self.requests.append(request)
        return CompletionResult(text=self._text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


_VERDICT_RESPONSE = """```json
{"status": "aprovado", "findings": "OK", "risks": "", "recommendations": "", "justification": "Meets checklist."}
```"""


def test_convene_uses_the_configured_committee_max_tokens():
    """Secret-hardening / cost-safety pass (2026-08-26): convene (via _run_committee_member) must
    actually thread its own _COMMITTEE_MAX_TOKENS=8192 through to the CompletionRequest — not just
    declare the constant and leave execute_and_persist's generic 4096 default in effect."""
    slug = f"test-{uuid.uuid4().hex[:8]}"
    with session_scope() as session:
        projects = SqlProjectRepository(session)
        pipelines = SqlPipelineRepository(session)
        project = projects.create(Project(id=None, slug=slug, name="Test Project"))
        specialist = projects.upsert_specialist(
            SpecialistDefinition(id=None, project_id=project.id, key="security-engineer", role="Security Engineer", system_prompt_body="Paranoid by default.")
        )
        demand = SqlDemandRepository(session).create(Demand(id=None, project_id=project.id, title="Add validation", description="Add input validation."))
        run = pipelines.create_run(PipelineRun(id=None, demand_id=demand.id))
        stage = pipelines.create_stage(PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.COMMITTEE))

        provider = _CapturingAIProvider(_VERDICT_RESPONSE)
        convene(provider, pipelines, run.id, stage.id, demand, ["code_change"], [specialist], round_number=1, prior_analyses=[])

        assert len(provider.requests) == 1
        assert provider.requests[0].max_tokens == 8192


def test_convene_with_a_commit_callback_runs_the_roster_concurrently_and_still_maps_verdicts_correctly():
    """Plano de Saneamento M10 (2026-10-10): when `commit` is given (the real production path,
    unlike the commit=None test above), convene must take the concurrent execute_jobs_concurrently
    path — and still produce exactly one IndividualVerdict per roster member, correctly matched to
    that member (not mixed up by concurrent completion order)."""
    slug = f"test-{uuid.uuid4().hex[:8]}"
    with session_scope() as session:
        projects = SqlProjectRepository(session)
        pipelines = SqlPipelineRepository(session)
        project = projects.create(Project(id=None, slug=slug, name="Test Project"))
        reviewer = projects.upsert_specialist(
            SpecialistDefinition(id=None, project_id=project.id, key="code-reviewer", role="Code Reviewer", system_prompt_body="x")
        )
        security = projects.upsert_specialist(
            SpecialistDefinition(id=None, project_id=project.id, key="security-engineer", role="Security Engineer", system_prompt_body="x")
        )
        demand = SqlDemandRepository(session).create(Demand(id=None, project_id=project.id, title="x", description="y"))
        run = pipelines.create_run(PipelineRun(id=None, demand_id=demand.id))
        stage = pipelines.create_stage(PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.COMMITTEE))

        class _PerSpecialistVerdictProvider:
            def complete(self, request: CompletionRequest) -> CompletionResult:
                key = request.metadata["specialist_key"]
                text = (
                    '```json\n{"status": "reprovado", "findings": "blocking issue", "risks": "", '
                    '"recommendations": "", "justification": "x"}\n```'
                    if key == security.key
                    else '```json\n{"status": "aprovado", "findings": "", "risks": "", "recommendations": "", "justification": "x"}\n```'
                )
                return CompletionResult(text=text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})

        decision = convene(
            _PerSpecialistVerdictProvider(), pipelines, run.id, stage.id, demand, ["code_change"], [reviewer, security],
            round_number=1, prior_analyses=[], max_workers=2, commit=session.commit,
        )

        verdicts_by_key = {v.specialist_key: v.status for v in decision.individual_verdicts}
        assert str(verdicts_by_key[reviewer.key]) == "aprovado"
        assert str(verdicts_by_key[security.key]) == "reprovado"
        assert str(decision.consolidated_verdict) == "reprovado"  # worst verdict wins
