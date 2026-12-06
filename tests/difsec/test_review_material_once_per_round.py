"""The verification material is fetched once per pipeline run and that one result reaches every
reviewer of the round — never one fetch per specialist, and none at all where no reviewer is
called (approve/reject). See application/demand_service.py:_build_pipeline_deps.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from psycortex.application import committee_service, demand_service, pipeline_orchestrator
from psycortex.domain.entities import Demand, SpecialistDefinition
from psycortex.domain.ports import CompletionResult

_MATERIAL = "Material de verificação <conteúdo único desta rodada>"
_VERDICT = '```json\n{"status": "aprovado", "findings": "ok", "risks": "", "recommendations": "", "justification": "j"}\n```'
_ANALYSIS = '```json\n{"analysis": "ok", "components_researched": [], "decision_candidate": null}\n```'


class _RecordingProvider:
    def __init__(self, reply: str):
        self._reply = reply
        self.user_messages: list[str] = []

    def complete(self, request):
        self.user_messages.append(request.user_message)
        return CompletionResult(text=self._reply, model="fake", stop_reason="end_turn", usage=None, raw_response={})


class _FakePipelineRepo:
    def __init__(self):
        self._next_id = 0

    def _with_id(self, entity):
        self._next_id += 1
        entity.id = self._next_id
        return entity

    create_stage = create_execution = create_committee_decision = _with_id

    def finish_execution(self, execution):
        return execution

    def finish_stage(self, *args, **kwargs):
        return None


@pytest.fixture
def build_calls(monkeypatch):
    calls: list[int] = []

    def fake_build(project, demand, changed_files):
        calls.append(demand.id)
        return _MATERIAL

    monkeypatch.setattr(demand_service.review_material_service, "build_review_material", fake_build)
    monkeypatch.setattr(demand_service, "get_repository_source", lambda: SimpleNamespace(fetch_local_path=lambda project: None))
    for factory in ("get_ai_provider", "get_graph_memory", "get_docgen_engine", "get_context_engine"):
        monkeypatch.setattr(demand_service, factory, lambda: None)
    return calls


def _repos():
    return SimpleNamespace(
        pipelines=None, documents=None, knowledge=None, mentor=None, playbook_snapshots=None, commit=lambda: None,
        demand_file_artifacts=SimpleNamespace(list_for_demand=lambda demand_id: [SimpleNamespace(file_path="a.cs", source="git_diff")]),
    )


_PROJECT = SimpleNamespace(id=1, slug="default", specialist_concurrency=2)
_DEMAND = Demand(id=7, project_id=1, title="Revisão de código", description="diff", analyzed_commit="abc")


def test_material_is_fetched_once_for_a_pipeline_run_and_never_for_approve_or_reject(build_calls):
    run_deps = demand_service._build_pipeline_deps(_repos(), _PROJECT, _DEMAND, with_review_material=True)
    assert build_calls == [7]
    assert run_deps.review_material == _MATERIAL

    # approve_and_resume_demand / reject_demand build their deps without asking for it.
    other_deps = demand_service._build_pipeline_deps(_repos(), _PROJECT, _DEMAND)
    assert build_calls == [7]
    assert other_deps.review_material == ""


def test_every_reviewer_of_the_round_receives_the_one_material_with_no_further_fetch(build_calls):
    """Five reviewers across both stages of a round, one fetch, and none of them loses coverage."""
    deps = demand_service._build_pipeline_deps(_repos(), _PROJECT, _DEMAND, with_review_material=True)
    specialists = [SpecialistDefinition(id=i, project_id=1, key=f"esp-{i}", role="r", system_prompt_body="p") for i in range(1, 6)]
    repo = _FakePipelineRepo()

    implementers = _RecordingProvider(_ANALYSIS)
    stage_deps = SimpleNamespace(
        ai_provider=implementers, pipeline_repo=repo, commit=lambda: None, repository_path=None, project_id=1,
        specialist_concurrency=2, review_material=deps.review_material, playbook_snapshot_repo=None, context_engine=None,
    )
    config = SimpleNamespace(playbook_guidance_by_key={}, playbook_ids_by_key={})
    pipeline_orchestrator._run_specialist_execution_stage(
        stage_deps, SimpleNamespace(id=1), _DEMAND, specialists[:2], config, round_number=1, rejected_items=[], pending_items=[],
    )

    committee = _RecordingProvider(_VERDICT)
    committee_service.convene(
        committee, repo, pipeline_run_id=1, pipeline_stage_id=1, demand=_DEMAND, change_types=["git_diff_review"],
        roster=specialists[2:], round_number=1, prior_analyses=[], review_material=deps.review_material,
    )

    assert len(implementers.user_messages) == 2 and len(committee.user_messages) == 3
    assert all(_MATERIAL in message for message in implementers.user_messages + committee.user_messages)
    assert build_calls == [7]
