"""AI cost-orchestration Etapa D (ADR-0020): triage must never touch the mandatory floor
(always_include_in_committee_for), and must degrade to "keep the full roster" on any failure —
never a silent under-convocation."""

from __future__ import annotations

import uuid

from psycortex.application.triage_service import select_triaged_roster, split_mandatory_and_discretionary
from psycortex.domain.entities import Demand, PipelineRun, PipelineStage, Project, SpecialistDefinition
from psycortex.domain.enums import StageType
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlDemandRepository, SqlPipelineRepository, SqlProjectRepository

_MANDATORY = SpecialistDefinition(
    id=1, project_id=1, key="compliance-engineer", role="Compliance Engineer", system_prompt_body="x",
    always_include_in_committee_for=["code_change"],
)
_DISCRETIONARY_A = SpecialistDefinition(id=2, project_id=1, key="code-reviewer", role="Code Reviewer", system_prompt_body="x")
_DISCRETIONARY_B = SpecialistDefinition(id=3, project_id=1, key="chief-architect", role="Chief Architect", system_prompt_body="x")
_ROSTER = [_MANDATORY, _DISCRETIONARY_A, _DISCRETIONARY_B]


def test_split_mandatory_and_discretionary_separates_by_always_include_in_committee_for():
    mandatory, discretionary = split_mandatory_and_discretionary(_ROSTER, ["code_change"])
    assert mandatory == [_MANDATORY]
    assert discretionary == [_DISCRETIONARY_A, _DISCRETIONARY_B]


def test_split_mandatory_and_discretionary_no_match_means_everyone_discretionary():
    mandatory, discretionary = split_mandatory_and_discretionary(_ROSTER, ["documentation_change"])
    assert mandatory == []
    assert discretionary == _ROSTER


class _ScriptedAIProvider:
    def __init__(self, text: str):
        self._text = text
        self.calls: list[CompletionRequest] = []

    def complete(self, request: CompletionRequest) -> CompletionResult:
        self.calls.append(request)
        return CompletionResult(text=self._text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


class _RaisingAIProvider:
    def complete(self, request: CompletionRequest) -> CompletionResult:
        raise RuntimeError("simulated provider outage")


def _make_demand(session) -> tuple[int, object, object]:
    slug = f"test-{uuid.uuid4().hex[:8]}"
    projects = SqlProjectRepository(session)
    demands = SqlDemandRepository(session)
    pipelines = SqlPipelineRepository(session)
    project = projects.create(Project(id=None, slug=slug, name="Test Project"))
    demand = demands.create(Demand(id=None, project_id=project.id, title="Add input validation", description="Add validation."))
    run = pipelines.create_run(PipelineRun(id=None, demand_id=demand.id))
    stage = pipelines.create_stage(PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.COMMITTEE))
    return demand, stage, pipelines


def test_select_triaged_roster_keeps_only_the_returned_discretionary_keys():
    with session_scope() as session:
        demand, stage, pipelines = _make_demand(session)
        provider = _ScriptedAIProvider('```json\n{"keep_specialist_keys": ["chief-architect"]}\n```')

        result = select_triaged_roster(provider, pipelines, stage.id, demand, ["code_change"], _ROSTER)

        assert result == sorted([_MANDATORY, _DISCRETIONARY_B], key=lambda s: s.key)
        assert len(provider.calls) == 1


def test_select_triaged_roster_empty_keep_list_still_keeps_mandatory_floor():
    with session_scope() as session:
        demand, stage, pipelines = _make_demand(session)
        provider = _ScriptedAIProvider('```json\n{"keep_specialist_keys": []}\n```')

        result = select_triaged_roster(provider, pipelines, stage.id, demand, ["code_change"], _ROSTER)

        assert result == [_MANDATORY]


def test_select_triaged_roster_skips_the_call_entirely_when_roster_is_floor_only():
    with session_scope() as session:
        demand, stage, pipelines = _make_demand(session)
        provider = _ScriptedAIProvider('```json\n{"keep_specialist_keys": []}\n```')

        result = select_triaged_roster(provider, pipelines, stage.id, demand, ["code_change"], [_MANDATORY])

        assert result == [_MANDATORY]
        assert provider.calls == []  # nothing discretionary to triage — no wasted call


def test_select_triaged_roster_malformed_json_keeps_full_roster():
    with session_scope() as session:
        demand, stage, pipelines = _make_demand(session)
        provider = _ScriptedAIProvider("not json at all")

        result = select_triaged_roster(provider, pipelines, stage.id, demand, ["code_change"], _ROSTER)

        assert result == _ROSTER


def test_select_triaged_roster_wrong_shape_keeps_full_roster():
    with session_scope() as session:
        demand, stage, pipelines = _make_demand(session)
        provider = _ScriptedAIProvider('```json\n{"keep_specialist_keys": "chief-architect"}\n```')  # string, not a list

        result = select_triaged_roster(provider, pipelines, stage.id, demand, ["code_change"], _ROSTER)

        assert result == _ROSTER


def test_select_triaged_roster_hallucinated_key_keeps_full_roster():
    with session_scope() as session:
        demand, stage, pipelines = _make_demand(session)
        provider = _ScriptedAIProvider('```json\n{"keep_specialist_keys": ["does-not-exist"]}\n```')

        result = select_triaged_roster(provider, pipelines, stage.id, demand, ["code_change"], _ROSTER)

        assert result == _ROSTER


def test_select_triaged_roster_uses_the_configured_triage_max_tokens():
    """Secret-hardening / cost-safety pass (2026-08-26): select_triaged_roster must actually
    thread its own _TRIAGE_MAX_TOKENS=1024 through to the CompletionRequest — not just declare
    the constant and leave execute_and_persist's generic 4096 default in effect."""
    with session_scope() as session:
        demand, stage, pipelines = _make_demand(session)
        provider = _ScriptedAIProvider('```json\n{"keep_specialist_keys": ["chief-architect"]}\n```')

        select_triaged_roster(provider, pipelines, stage.id, demand, ["code_change"], _ROSTER)

        assert len(provider.calls) == 1
        assert provider.calls[0].max_tokens == 1024


def test_select_triaged_roster_provider_failure_keeps_full_roster():
    with session_scope() as session:
        demand, stage, pipelines = _make_demand(session)

        result = select_triaged_roster(_RaisingAIProvider(), pipelines, stage.id, demand, ["code_change"], _ROSTER)

        assert result == _ROSTER

