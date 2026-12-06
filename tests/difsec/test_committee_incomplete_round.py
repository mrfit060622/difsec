"""A committee member whose call fails must never become a vote.

Real incident (demanda #7, 2026-10-13): four of five committee calls failed on the provider's
session limit, each was recorded as necessita_ajustes, and the round read exactly like one where
the specialists had found problems. See domain/enums.py:CommitteeVerdict.NAO_AVALIADO.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from psycortex.application import committee_service, demand_service, pipeline_orchestrator
from psycortex.domain.entities import Demand, SpecialistDefinition
from psycortex.domain.enums import CommitteeVerdict, DemandStatus
from psycortex.domain.ports import CompletionResult


class _FakePipelineRepo:
    """Only what committee_service.convene touches on its sequential (commit=None) path."""

    def __init__(self):
        self.executions = []

    def create_execution(self, execution):
        execution.id = len(self.executions) + 1
        self.executions.append(execution)
        return execution

    def create_committee_decision(self, decision):
        decision.id = 1
        return decision


class _ScriptedProvider:
    """Answers each specialist with its scripted reply; an Exception in the script is raised
    instead, the way a provider error / session limit / timeout reaches the pipeline."""

    def __init__(self, replies: dict[str, object]):
        self._replies = replies

    def complete(self, request):
        reply = self._replies[request.metadata["specialist_key"]]
        if isinstance(reply, Exception):
            raise reply
        return CompletionResult(text=reply, model="fake", stop_reason="end_turn", usage=None, raw_response={})


def _verdict(status: str) -> str:
    body = {"status": status, "findings": f"achado ({status})", "risks": "", "recommendations": f"recomendação ({status})", "justification": "j"}
    return f"```json\n{json.dumps(body)}\n```"


def _convene(replies: dict[str, object]):
    roster = [
        SpecialistDefinition(id=index, project_id=1, key=key, role=key, system_prompt_body="persona")
        for index, key in enumerate(replies, start=1)
    ]
    demand = Demand(id=7, project_id=1, title="Revisão de código", description="diff")
    return committee_service.convene(
        _ScriptedProvider(replies), _FakePipelineRepo(), pipeline_run_id=1, pipeline_stage_id=1, demand=demand,
        change_types=["git_diff_review"], roster=roster, round_number=1, prior_analyses=[],
    )


@pytest.fixture(autouse=True)
def _no_retry_backoff(monkeypatch):
    monkeypatch.setattr("psycortex.infrastructure.retry.time.sleep", lambda _seconds: None)


SESSION_LIMIT = RuntimeError("Claude Bridge: You've hit your session limit")


def test_failed_call_is_not_a_vote_and_the_round_is_incomplete():
    decision = _convene({"chief-architect": _verdict("aprovado_com_recomendacoes"), "security-engineer": SESSION_LIMIT})

    by_key = {v.specialist_key: v for v in decision.individual_verdicts}
    assert by_key["security-engineer"].status == CommitteeVerdict.NAO_AVALIADO
    assert "session limit" in by_key["security-engineer"].findings
    assert by_key["chief-architect"].status == CommitteeVerdict.APROVADO_COM_RECOMENDACOES

    assert decision.consolidated_verdict == CommitteeVerdict.RODADA_INCOMPLETA
    assert decision.consolidated_verdict != CommitteeVerdict.NECESSITA_AJUSTES
    # The failure is not a finding against the change, nor an approval of it.
    assert decision.rejected_items == []
    assert decision.pending_items == []
    assert decision.approved_items == ["achado (aprovado_com_recomendacoes)"]
    assert "security-engineer" in decision.summary and "Rodada incompleta" in decision.summary


def test_incomplete_round_is_distinguishable_from_a_judged_one():
    judged = _convene({"chief-architect": _verdict("aprovado"), "security-engineer": _verdict("necessita_ajustes")})
    incomplete = _convene({"chief-architect": _verdict("aprovado"), "security-engineer": SESSION_LIMIT})

    assert judged.consolidated_verdict == CommitteeVerdict.NECESSITA_AJUSTES
    assert judged.consolidated_verdict.is_judgment
    assert incomplete.consolidated_verdict == CommitteeVerdict.RODADA_INCOMPLETA
    assert not incomplete.consolidated_verdict.is_judgment
    assert judged.summary != incomplete.summary


def test_every_call_failing_is_incomplete_not_necessita_ajustes():
    decision = _convene({"code-reviewer": SESSION_LIMIT, "security-engineer": TimeoutError("timed out")})

    assert {v.status for v in decision.individual_verdicts} == {CommitteeVerdict.NAO_AVALIADO}
    assert decision.consolidated_verdict == CommitteeVerdict.RODADA_INCOMPLETA


def test_a_real_blocking_verdict_does_not_turn_an_incomplete_round_into_a_verdict():
    decision = _convene({"code-reviewer": _verdict("reprovado"), "security-engineer": SESSION_LIMIT})

    assert decision.consolidated_verdict == CommitteeVerdict.RODADA_INCOMPLETA
    # What the members who did answer found is still on record.
    assert decision.rejected_items == ["achado (reprovado)"]
    assert "reprovado" in decision.summary


@pytest.mark.parametrize("reply", ["sem json nenhum", _verdict("nao_avaliado"), _verdict("rodada_incompleta"), _verdict("talvez"), '```json\n{"findings": "x"}\n```'])
def test_answer_without_a_usable_verdict_is_not_evaluated(reply):
    decision = _convene({"code-reviewer": reply})

    assert decision.individual_verdicts[0].status == CommitteeVerdict.NAO_AVALIADO
    assert decision.consolidated_verdict == CommitteeVerdict.RODADA_INCOMPLETA


def test_fully_judged_rounds_consolidate_as_before():
    assert _convene({"a": _verdict("aprovado"), "b": _verdict("sem_impacto")}).consolidated_verdict == CommitteeVerdict.APROVADO
    assert _convene({"a": _verdict("reprovado"), "b": _verdict("necessita_ajustes")}).consolidated_verdict == CommitteeVerdict.REPROVADO


@pytest.mark.parametrize(
    ("verdict", "expected_run_status"),
    [(CommitteeVerdict.RODADA_INCOMPLETA, DemandStatus.NEEDS_HUMAN_REVIEW), (CommitteeVerdict.APROVADO, DemandStatus.COMPLETED)],
)
def test_pipeline_stops_on_an_incomplete_round_instead_of_completing(monkeypatch, verdict, expected_run_status):
    finished = []
    pipeline_repo = SimpleNamespace(
        create_run=lambda run: SimpleNamespace(id=1), finish_run=lambda run_id, status: finished.append(status),
    )
    deps = SimpleNamespace(pipeline_repo=pipeline_repo, commit=lambda: None)
    for stage in ("_run_intake_stage", "_run_documentation_stage", "_run_knowledge_stage", "_run_mentor_stage", "_run_completion_stage"):
        monkeypatch.setattr(pipeline_orchestrator, stage, lambda *args, **kwargs: None)
    monkeypatch.setattr(pipeline_orchestrator, "_run_routing_stage", lambda *args, **kwargs: [])
    monkeypatch.setattr(pipeline_orchestrator, "_run_specialist_execution_stage", lambda *args, **kwargs: [])
    monkeypatch.setattr(pipeline_orchestrator, "_run_committee_stage", lambda *args, **kwargs: SimpleNamespace(consolidated_verdict=verdict))

    demand = Demand(id=7, project_id=1, title="t", description="d")
    pipeline_orchestrator.run_demand_pipeline(deps, demand, [], config=None)

    assert finished == [str(expected_run_status)]


def test_incomplete_round_cannot_be_approved():
    assert not CommitteeVerdict.RODADA_INCOMPLETA.is_judgment
    assert not CommitteeVerdict.RODADA_INCOMPLETA.blocks_approval  # it is not a blocking *verdict* either

    def repos_with(verdict):
        decision = SimpleNamespace(consolidated_verdict=verdict)
        pipelines = SimpleNamespace(get_run_by_demand=lambda _id: SimpleNamespace(id=1), list_committee_decisions=lambda _id: [decision])
        return SimpleNamespace(pipelines=pipelines)

    assert demand_service.incomplete_round_approval_error(repos_with(CommitteeVerdict.RODADA_INCOMPLETA), 7)
    assert demand_service.incomplete_round_approval_error(repos_with(CommitteeVerdict.NECESSITA_AJUSTES), 7) is None
