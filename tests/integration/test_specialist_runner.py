"""Phase 2 acceptance check: specialist_runner persists a SpecialistExecution with prompt+output,
using a fake AIProvider (deterministic, no network/API cost)."""

from __future__ import annotations

import uuid

from psycortex.application.specialist_runner import execute_and_persist, run_specialist
from psycortex.domain.entities import Demand, PipelineRun, PipelineStage, Project, SpecialistDefinition
from psycortex.domain.enums import SpecialistRole, StageStatus, StageType
from psycortex.domain.ports import AIProvider, CompletionRequest, CompletionResult
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlDemandRepository, SqlPipelineRepository, SqlProjectRepository


class FakeAIProvider:
    """Test double satisfying the AIProvider Protocol structurally."""

    def __init__(self, canned_text: str):
        self._canned_text = canned_text
        self.requests: list[CompletionRequest] = []

    def complete(self, request: CompletionRequest) -> CompletionResult:
        self.requests.append(request)
        return CompletionResult(text=self._canned_text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 10, "output_tokens": 20}, raw_response={})


CANNED_RESPONSE = """```json
{
  "analysis": "The endpoint lacks input validation; recommend adding a schema-based validator.",
  "components_researched": [
    {"name": "pydantic", "kind": "library", "reason": "request body validation", "adopted_solution": "Added a Pydantic model for the registration payload"}
  ],
  "decision_candidate": null
}
```"""


def test_specialist_runner_persists_execution():
    provider: AIProvider = FakeAIProvider(CANNED_RESPONSE)
    slug = f"test-{uuid.uuid4().hex[:8]}"

    with session_scope() as session:
        projects = SqlProjectRepository(session)
        demands = SqlDemandRepository(session)
        pipelines = SqlPipelineRepository(session)

        project = projects.create(Project(id=None, slug=slug, name="Test Project"))
        specialist = projects.upsert_specialist(
            SpecialistDefinition(
                id=None,
                project_id=project.id,
                key="software-engineer",
                role="Software Engineer",
                system_prompt_body="You implement the smallest change that fully solves the problem.",
            )
        )
        demand = demands.create(
            Demand(id=None, project_id=project.id, title="Add input validation", description="Add input validation to the registration endpoint.")
        )
        run = pipelines.create_run(PipelineRun(id=None, demand_id=demand.id))
        stage = pipelines.create_stage(PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.SPECIALIST_EXECUTION))

        execution = run_specialist(provider, pipelines, stage.id, specialist, demand, role=SpecialistRole.IMPLEMENTER)

        assert execution.id is not None
        assert execution.status == StageStatus.COMPLETED
        assert execution.model_used == "fake-model"
        assert "pydantic" in execution.raw_output
        assert execution.prompt_sent != ""
        assert len(provider.requests) == 1
        assert provider.requests[0].system_prompt != ""

    with session_scope() as session:
        pipelines = SqlPipelineRepository(session)
        persisted = pipelines.list_executions(stage.id)
        assert len(persisted) == 1
        assert persisted[0].raw_output == execution.raw_output


CANNED_RESPONSE_WITH_CONFIDENCE = """```json
{
  "analysis": "Added a typed validator.",
  "components_researched": [],
  "decision_candidate": null,
  "confidence": 0.85,
  "confidence_rationale": "Straightforward, well-tested pattern already used elsewhere in the codebase."
}
```"""

CANNED_RESPONSE_WITHOUT_CONFIDENCE = """```json
{"analysis": "Added a typed validator.", "components_researched": [], "decision_candidate": null}
```"""

CANNED_RESPONSE_OUT_OF_RANGE_CONFIDENCE = """```json
{"analysis": "x", "components_researched": [], "decision_candidate": null, "confidence": 4.2}
```"""


def _make_demand_and_specialist(session):
    slug = f"test-{uuid.uuid4().hex[:8]}"
    projects = SqlProjectRepository(session)
    demands = SqlDemandRepository(session)
    pipelines = SqlPipelineRepository(session)
    project = projects.create(Project(id=None, slug=slug, name="Test Project"))
    specialist = projects.upsert_specialist(
        SpecialistDefinition(
            id=None, project_id=project.id, key="software-engineer", role="Software Engineer", system_prompt_body="Implement changes."
        )
    )
    demand = demands.create(Demand(id=None, project_id=project.id, title="Add input validation", description="Add validation."))
    run = pipelines.create_run(PipelineRun(id=None, demand_id=demand.id))
    stage = pipelines.create_stage(PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.SPECIALIST_EXECUTION))
    return pipelines, stage, specialist, demand


def test_execute_and_persist_extracts_self_reported_confidence():
    with session_scope() as session:
        pipelines, stage, specialist, demand = _make_demand_and_specialist(session)
        execution = run_specialist(FakeAIProvider(CANNED_RESPONSE_WITH_CONFIDENCE), pipelines, stage.id, specialist, demand)
        assert execution.confidence == 0.85
        assert "Straightforward" in execution.confidence_rationale


def test_execute_and_persist_confidence_absent_stays_none_never_defaulted():
    """ADR-0009: a missing confidence value must never be coerced to 0 — it means "not reported"."""
    with session_scope() as session:
        pipelines, stage, specialist, demand = _make_demand_and_specialist(session)
        execution = run_specialist(FakeAIProvider(CANNED_RESPONSE_WITHOUT_CONFIDENCE), pipelines, stage.id, specialist, demand)
        assert execution.confidence is None
        assert execution.confidence_rationale is None


def test_execute_and_persist_ignores_out_of_range_confidence_without_failing():
    with session_scope() as session:
        pipelines, stage, specialist, demand = _make_demand_and_specialist(session)
        execution = run_specialist(FakeAIProvider(CANNED_RESPONSE_OUT_OF_RANGE_CONFIDENCE), pipelines, stage.id, specialist, demand)
        assert execution.status == StageStatus.COMPLETED
        assert execution.confidence is None


def _make_specialist_with_tier(session, *, model_tier: str = "standard", model_override: str | None = None):
    slug = f"test-{uuid.uuid4().hex[:8]}"
    projects = SqlProjectRepository(session)
    demands = SqlDemandRepository(session)
    pipelines = SqlPipelineRepository(session)
    project = projects.create(Project(id=None, slug=slug, name="Test Project"))
    specialist = projects.upsert_specialist(
        SpecialistDefinition(
            id=None, project_id=project.id, key="software-engineer", role="Software Engineer",
            system_prompt_body="Implement changes.", model_tier=model_tier, model_override=model_override,
        )
    )
    demand = demands.create(Demand(id=None, project_id=project.id, title="Add input validation", description="Add validation."))
    run = pipelines.create_run(PipelineRun(id=None, demand_id=demand.id))
    stage = pipelines.create_stage(PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.SPECIALIST_EXECUTION))
    return pipelines, stage, specialist, demand


def test_execute_and_persist_standard_tier_produces_no_model_override():
    """AI cost-orchestration Etapa C (ADR-0019): the default tier must be a true no-op — every
    specialist that predates model_tier keeps calling the provider's own default_model."""
    with session_scope() as session:
        pipelines, stage, specialist, demand = _make_specialist_with_tier(session, model_tier="standard")
        provider = FakeAIProvider(CANNED_RESPONSE)
        run_specialist(provider, pipelines, stage.id, specialist, demand)
        assert "model_override" not in provider.requests[0].metadata


def test_execute_and_persist_economy_tier_resolves_via_model_tiers_yaml():
    from psycortex.infrastructure.llm.model_tier_loader import load_model_tiers

    expected_model = load_model_tiers()[("anthropic", "economy")]
    with session_scope() as session:
        pipelines, stage, specialist, demand = _make_specialist_with_tier(session, model_tier="economy")
        provider = FakeAIProvider(CANNED_RESPONSE)
        run_specialist(provider, pipelines, stage.id, specialist, demand)
        assert provider.requests[0].metadata["model_override"] == expected_model


def test_execute_and_persist_model_override_wins_over_tier():
    with session_scope() as session:
        pipelines, stage, specialist, demand = _make_specialist_with_tier(session, model_tier="economy", model_override="pinned-model")
        provider = FakeAIProvider(CANNED_RESPONSE)
        run_specialist(provider, pipelines, stage.id, specialist, demand)
        assert provider.requests[0].metadata["model_override"] == "pinned-model"


def test_execute_and_persist_unknown_tier_degrades_to_no_override_never_raises():
    with session_scope() as session:
        pipelines, stage, specialist, demand = _make_specialist_with_tier(session, model_tier="does-not-exist")
        provider = FakeAIProvider(CANNED_RESPONSE)
        execution = run_specialist(provider, pipelines, stage.id, specialist, demand)
        assert execution.status == StageStatus.COMPLETED
        assert "model_override" not in provider.requests[0].metadata


def test_execute_and_persist_default_max_tokens_is_4096():
    """Found the hard way (2026-08-22): a proactive audit response longer than the default got
    silently truncated mid-JSON, losing real findings — this default must stay explicit and
    tested, not accidentally drift."""
    with session_scope() as session:
        pipelines, stage, specialist, demand = _make_demand_and_specialist(session)
        provider = FakeAIProvider(CANNED_RESPONSE)
        execute_and_persist(provider, pipelines, specialist, SpecialistRole.IMPLEMENTER, "sys", "msg", pipeline_stage_id=stage.id, demand_id=demand.id)
        assert provider.requests[0].max_tokens == 4096


def test_execute_and_persist_honors_a_custom_max_tokens():
    with session_scope() as session:
        pipelines, stage, specialist, demand = _make_demand_and_specialist(session)
        provider = FakeAIProvider(CANNED_RESPONSE)
        execute_and_persist(
            provider, pipelines, specialist, SpecialistRole.IMPLEMENTER, "sys", "msg",
            pipeline_stage_id=stage.id, demand_id=demand.id, max_tokens=16000,
        )
        assert provider.requests[0].max_tokens == 16000


class FlakyThenSucceedsAIProvider:
    """Fails on its first call, succeeds on the second — simulates the claude_bridge's observed
    intermittent 500 followed immediately by a working call."""

    def __init__(self, canned_text: str):
        self._canned_text = canned_text
        self.requests: list[CompletionRequest] = []

    def complete(self, request: CompletionRequest) -> CompletionResult:
        self.requests.append(request)
        if len(self.requests) == 1:
            raise RuntimeError("transient 500")
        return CompletionResult(text=self._canned_text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 10, "output_tokens": 20}, raw_response={})


class AlwaysFailsAIProvider:
    def __init__(self):
        self.requests: list[CompletionRequest] = []

    def complete(self, request: CompletionRequest) -> CompletionResult:
        self.requests.append(request)
        raise RuntimeError("persistently broken")


def test_execute_and_persist_retries_once_and_succeeds_on_a_transient_failure(monkeypatch):
    """ADR-0033: a single transient failure (the common case observed in practice) must not cost
    this specialist's perspective for the round — one retry recovers it. (The retry loop itself
    lives in infrastructure/retry.py as of Plano de Saneamento M9 — see tests/unit/test_retry.py
    for policy-level coverage; this is the integration smoke test confirming the wiring.)"""
    monkeypatch.setattr("psycortex.infrastructure.retry.time.sleep", lambda *_: None)
    with session_scope() as session:
        pipelines, stage, specialist, demand = _make_demand_and_specialist(session)
        provider = FlakyThenSucceedsAIProvider(CANNED_RESPONSE)
        execution = run_specialist(provider, pipelines, stage.id, specialist, demand)

        assert execution.status == StageStatus.COMPLETED
        assert execution.error is None
        assert len(provider.requests) == 2  # the original call + exactly one retry


def test_execute_and_persist_gives_up_after_one_retry_not_more(monkeypatch):
    """A genuinely broken provider must still fail fast into the existing graceful-degradation
    path — not retry indefinitely and compound delay for no benefit."""
    monkeypatch.setattr("psycortex.infrastructure.retry.time.sleep", lambda *_: None)
    with session_scope() as session:
        pipelines, stage, specialist, demand = _make_demand_and_specialist(session)
        provider = AlwaysFailsAIProvider()
        execution = run_specialist(provider, pipelines, stage.id, specialist, demand)

        assert execution.status == StageStatus.FAILED
        assert "persistently broken" in execution.error
        assert len(provider.requests) == 2  # original call + exactly one retry, never more


def test_execute_and_persist_skips_the_retry_when_the_failure_took_too_long(monkeypatch):
    """Plano de Saneamento M2 (2026-10-10), real incident 2026-10-08 (demanda #26): a call that
    failed only after 604s (both the original attempt and the retry hitting the same timeout back
    to back) must not get a blind retry — a failure that slow already paid for an attempt and is
    read as the provider being genuinely slow, not a fast transient blip. Simulates the duration
    without a real sleep by controlling time.monotonic() directly."""
    monkeypatch.setattr("psycortex.infrastructure.retry.time.sleep", lambda *_: None)
    fake_times = iter([0.0, 45.0])  # 45s elapsed > MAX_FAILURE_SECONDS_WORTH_RETRYING (30s)
    monkeypatch.setattr("psycortex.infrastructure.retry.time.monotonic", lambda: next(fake_times))
    with session_scope() as session:
        pipelines, stage, specialist, demand = _make_demand_and_specialist(session)
        provider = AlwaysFailsAIProvider()
        execution = run_specialist(provider, pipelines, stage.id, specialist, demand)

        assert execution.status == StageStatus.FAILED
        assert "persistently broken" in execution.error
        assert len(provider.requests) == 1  # no retry attempted — the one failure took too long


def test_execute_and_persist_refuses_an_oversized_prompt_without_calling_the_provider():
    """Real incident (2026-10-06, demand #20): an 816,887-character prompt (wrong base_ref in a
    git-diff review, since fixed upstream) made every specialist call fail with an opaque "500
    Internal Server Error" from the local Claude Bridge. This guard catches any oversized prompt —
    regardless of which caller produced it, including a `redo_analysis` on an old demand created
    before an upstream size cap existed — before ever spending a real network call on it."""
    with session_scope() as session:
        pipelines, stage, specialist, demand = _make_demand_and_specialist(session)
        provider = FakeAIProvider(CANNED_RESPONSE)
        oversized_message = "x" * 400_000
        execution = execute_and_persist(
            provider, pipelines, specialist, SpecialistRole.IMPLEMENTER, "sys", oversized_message,
            pipeline_stage_id=stage.id, demand_id=demand.id,
        )
        assert execution.status == StageStatus.FAILED
        assert "400003" in execution.error  # len("sys") + len(oversized_message)
        assert "500 Internal Server Error" in execution.error
        assert len(provider.requests) == 0  # never called — that's the whole point of the guard


def test_execute_and_persist_allows_a_prompt_right_under_the_limit():
    with session_scope() as session:
        pipelines, stage, specialist, demand = _make_demand_and_specialist(session)
        provider = FakeAIProvider(CANNED_RESPONSE)
        execution = execute_and_persist(
            provider, pipelines, specialist, SpecialistRole.IMPLEMENTER, "sys", "x" * 100_000,
            pipeline_stage_id=stage.id, demand_id=demand.id,
        )
        assert execution.status == StageStatus.COMPLETED
        assert len(provider.requests) == 1


def test_run_specialist_uses_the_configured_specialist_max_tokens_not_the_generic_default():
    """Secret-hardening / cost-safety pass (2026-08-26): run_specialist (the normal demand flow's
    implementer/analysis call) must actually thread its own _SPECIALIST_MAX_TOKENS=8192 through to
    the CompletionRequest — not just declare the constant and leave execute_and_persist's generic
    4096 default in effect, the exact class of bug audit_service._AUDIT_MAX_TOKENS was fixing for
    the audit path."""
    with session_scope() as session:
        pipelines, stage, specialist, demand = _make_demand_and_specialist(session)
        provider = FakeAIProvider(CANNED_RESPONSE)
        run_specialist(provider, pipelines, stage.id, specialist, demand)
        assert provider.requests[0].max_tokens == 8192


# --- Plano de Saneamento M10 (2026-10-10): execute_jobs_concurrently -----------------------------

import threading
import time as _time

from psycortex.application.specialist_runner import ExecutionJob, execute_jobs_concurrently


def _make_n_specialists(session, n: int):
    """Same project/demand/stage as _make_demand_and_specialist, but with `n` distinct
    specialists sharing them — execute_jobs_concurrently's whole point is multiple independent
    specialists in the same round."""
    slug = f"test-{uuid.uuid4().hex[:8]}"
    projects = SqlProjectRepository(session)
    demands = SqlDemandRepository(session)
    pipelines = SqlPipelineRepository(session)
    project = projects.create(Project(id=None, slug=slug, name="Test Project"))
    specialists = [
        projects.upsert_specialist(
            SpecialistDefinition(id=None, project_id=project.id, key=f"specialist-{i}", role=f"Specialist {i}", system_prompt_body="x")
        )
        for i in range(n)
    ]
    demand = demands.create(Demand(id=None, project_id=project.id, title="x", description="y"))
    run = pipelines.create_run(PipelineRun(id=None, demand_id=demand.id))
    stage = pipelines.create_stage(PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.SPECIALIST_EXECUTION))
    return pipelines, stage, specialists, demand


class SlowAIProvider:
    """Each call sleeps for `delay_seconds`, tracking how many calls are in flight at once (peak
    concurrency actually observed) in a thread-safe way."""

    def __init__(self, delay_seconds: float):
        self._delay = delay_seconds
        self._lock = threading.Lock()
        self._in_flight = 0
        self.peak_in_flight = 0
        self.call_order: list[str] = []

    def complete(self, request: CompletionRequest) -> CompletionResult:
        with self._lock:
            self._in_flight += 1
            self.peak_in_flight = max(self.peak_in_flight, self._in_flight)
        _time.sleep(self._delay)
        with self._lock:
            self._in_flight -= 1
            self.call_order.append(request.metadata["specialist_key"])
        return CompletionResult(text=CANNED_RESPONSE, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def _jobs_for(specialists) -> list[ExecutionJob]:
    return [
        ExecutionJob(specialist=s, role=SpecialistRole.IMPLEMENTER, system_prompt="sys", user_message=f"msg-{s.key}")
        for s in specialists
    ]


def test_execute_jobs_concurrently_actually_overlaps_calls_in_time():
    """The whole point of M10: with max_workers=3 and 3 jobs that each take real wall-clock time,
    all 3 must be in flight at once at some point — not one at a time."""
    with session_scope() as session:
        pipelines, stage, specialists, demand = _make_n_specialists(session, 3)
        provider = SlowAIProvider(delay_seconds=0.2)

        executions = execute_jobs_concurrently(
            provider, pipelines, _jobs_for(specialists),
            pipeline_stage_id=stage.id, demand_id=demand.id, max_workers=3, commit=lambda: None,
        )

        assert provider.peak_in_flight == 3
        assert all(e.status == StageStatus.COMPLETED for e in executions)


def test_execute_jobs_concurrently_respects_max_workers_as_a_real_ceiling():
    """max_workers=1 must behave exactly like sequential execution — never 2 calls in flight at
    once — even though 3 jobs were submitted. Protects the server's own memory/CPU headroom
    (Plano de Saneamento, Project.specialist_concurrency's own docstring)."""
    with session_scope() as session:
        pipelines, stage, specialists, demand = _make_n_specialists(session, 3)
        provider = SlowAIProvider(delay_seconds=0.05)

        execute_jobs_concurrently(
            provider, pipelines, _jobs_for(specialists),
            pipeline_stage_id=stage.id, demand_id=demand.id, max_workers=1, commit=lambda: None,
        )

        assert provider.peak_in_flight == 1


def test_execute_jobs_concurrently_preserves_job_order_regardless_of_completion_order():
    """Job 0 is deliberately the slowest — it still must come back first in the returned list,
    since callers (pipeline_orchestrator, committee_service) zip the result against their own
    ordered specialist/roster list."""
    with session_scope() as session:
        pipelines, stage, specialists, demand = _make_n_specialists(session, 2)

        class VariableDelayProvider:
            def complete(self, request: CompletionRequest) -> CompletionResult:
                delay = 0.2 if request.metadata["specialist_key"] == specialists[0].key else 0.0
                _time.sleep(delay)
                return CompletionResult(
                    text=CANNED_RESPONSE, model="fake-model", stop_reason="end_turn",
                    usage={"input_tokens": 1, "output_tokens": 1}, raw_response={}, provider=request.metadata["specialist_key"],
                )

        executions = execute_jobs_concurrently(
            VariableDelayProvider(), pipelines, _jobs_for(specialists),
            pipeline_stage_id=stage.id, demand_id=demand.id, max_workers=2, commit=lambda: None,
        )

        assert [e.specialist_key_snapshot for e in executions] == [specialists[0].key, specialists[1].key]


def test_execute_jobs_concurrently_one_failure_does_not_affect_the_others(monkeypatch):
    monkeypatch.setattr("psycortex.infrastructure.retry.time.sleep", lambda *_: None)
    with session_scope() as session:
        pipelines, stage, specialists, demand = _make_n_specialists(session, 2)

        class OneFailsProvider:
            def complete(self, request: CompletionRequest) -> CompletionResult:
                if request.metadata["specialist_key"] == specialists[0].key:
                    raise RuntimeError("this one is broken")
                return CompletionResult(text=CANNED_RESPONSE, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})

        executions = execute_jobs_concurrently(
            OneFailsProvider(), pipelines, _jobs_for(specialists),
            pipeline_stage_id=stage.id, demand_id=demand.id, max_workers=2, commit=lambda: None,
        )

        assert executions[0].status == StageStatus.FAILED
        assert "this one is broken" in executions[0].error
        assert executions[1].status == StageStatus.COMPLETED
