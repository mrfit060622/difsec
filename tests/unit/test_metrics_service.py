"""Módulo 13 (Dashboard Avançado, ADR-0013): compute_project_metrics composes existing
repositories (list_for_project, the new list_runs_for_project, list_stages,
list_committee_decisions) into simple aggregates — no separate metrics table/service."""

from __future__ import annotations

import uuid
from datetime import datetime

from psycortex.application.metrics_service import compute_project_metrics
from psycortex.domain.cost import ModelPricing
from psycortex.domain.entities import CommitteeDecision, Demand, PipelineRun, PipelineStage, Project, SpecialistExecution
from psycortex.domain.enums import CommitteeVerdict, DemandStatus, StageStatus, StageType
from psycortex.infrastructure.db import models as m
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlDemandRepository, SqlPipelineRepository, SqlProjectRepository


def _seed_completed_run(session, project_id: int, committee_verdict: CommitteeVerdict) -> None:
    demands = SqlDemandRepository(session)
    pipelines = SqlPipelineRepository(session)

    demand = demands.create(Demand(id=None, project_id=project_id, title="Add input validation", description="..."))
    demands.update_status(demand.id, str(DemandStatus.COMPLETED))

    run = pipelines.create_run(PipelineRun(id=None, demand_id=demand.id))
    stage = pipelines.create_stage(PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.SPECIALIST_EXECUTION))
    pipelines.finish_stage(stage.id, str(StageStatus.COMPLETED), {})
    pipelines.finish_run(run.id, str(DemandStatus.COMPLETED))

    # Rewrite timestamps directly for deterministic duration math — the repository ports never
    # accept caller-supplied timestamps (started_at/finished_at are DB-generated), so this is the
    # only way to pin an exact, assertable duration instead of "however long this test took."
    run_row = session.get(m.PipelineRunModel, run.id)
    run_row.started_at = datetime(2026, 1, 1, 0, 0, 0)
    run_row.finished_at = datetime(2026, 1, 1, 0, 0, 10)
    stage_row = session.get(m.PipelineStageModel, stage.id)
    stage_row.started_at = datetime(2026, 1, 1, 0, 0, 0)
    stage_row.finished_at = datetime(2026, 1, 1, 0, 0, 4)
    session.flush()

    pipelines.create_committee_decision(
        CommitteeDecision(
            id=None, pipeline_run_id=run.id, round_number=1, change_types=["code_change"],
            participating_specialist_ids=[], individual_verdicts=[],
            consolidated_verdict=committee_verdict, summary="test",
        )
    )


def test_compute_project_metrics_aggregates_demands_runs_and_committee_outcomes():
    with session_scope() as session:
        project = SqlProjectRepository(session).create(Project(id=None, slug=f"metrics-test-{uuid.uuid4().hex[:8]}", name="Metrics Test"))
        _seed_completed_run(session, project.id, CommitteeVerdict.APROVADO)
        _seed_completed_run(session, project.id, CommitteeVerdict.NECESSITA_AJUSTES)

    metrics = compute_project_metrics(project.slug)

    assert metrics.demand_counts_by_status == {"completed": 2}
    assert metrics.average_pipeline_seconds == 10.0
    assert metrics.average_stage_seconds[str(StageType.SPECIALIST_EXECUTION)] == 4.0
    assert metrics.committee_first_round_total == 2
    assert metrics.committee_first_round_approval_rate == 0.5  # 1 of 2 blocks approval


def test_compute_project_metrics_handles_project_with_no_runs_without_dividing_by_zero():
    with session_scope() as session:
        project = SqlProjectRepository(session).create(Project(id=None, slug=f"metrics-empty-{uuid.uuid4().hex[:8]}", name="Empty"))

    metrics = compute_project_metrics(project.slug)

    assert metrics.demand_counts_by_status == {}
    assert metrics.average_pipeline_seconds is None
    assert metrics.average_stage_seconds == {}
    assert metrics.committee_first_round_approval_rate is None
    assert metrics.committee_first_round_total == 0


def test_compute_project_metrics_returns_none_for_unknown_project():
    assert compute_project_metrics(f"does-not-exist-{uuid.uuid4().hex[:8]}") is None


def test_compute_project_metrics_aggregates_cost_by_specialist_month_and_demand():
    """AI cost-orchestration (ADR-0017): cost is derived on demand from usage_json/provider_used/
    model_used against an explicitly injected price table — never the real, editable
    model_pricing.yaml — so this test stays deterministic regardless of future price edits."""
    pricing_table = {
        ("anthropic", "claude-sonnet-5"): ModelPricing(
            provider="anthropic", model="claude-sonnet-5",
            input_price_per_million_tokens=3.0, output_price_per_million_tokens=15.0,
            cache_write_price_per_million_tokens=3.75, cache_read_price_per_million_tokens=0.30,
        ),
    }

    with session_scope() as session:
        project = SqlProjectRepository(session).create(Project(id=None, slug=f"metrics-cost-{uuid.uuid4().hex[:8]}", name="Cost Test"))
        demands = SqlDemandRepository(session)
        pipelines = SqlPipelineRepository(session)

        demand = demands.create(Demand(id=None, project_id=project.id, title="Add validation", description="..."))
        run = pipelines.create_run(PipelineRun(id=None, demand_id=demand.id))
        stage = pipelines.create_stage(PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.SPECIALIST_EXECUTION))

        # Priced call: 1M input + 1M output tokens against the injected Sonnet pricing -> $18.00.
        priced_execution = pipelines.create_execution(
            SpecialistExecution(
                id=None, pipeline_stage_id=stage.id, specialist_id=None,
                specialist_key_snapshot="software-engineer", specialist_role_snapshot="implementer",
                prompt_sent="p", raw_output="r", model_used="claude-sonnet-5", provider_used="anthropic",
                usage_json={"input_tokens": 1_000_000, "output_tokens": 1_000_000},
            )
        )
        # Unpriced call: model has no entry in the injected pricing table -> excluded from totals.
        pipelines.create_execution(
            SpecialistExecution(
                id=None, pipeline_stage_id=stage.id, specialist_id=None,
                specialist_key_snapshot="qa-engineer", specialist_role_snapshot="advisor",
                prompt_sent="p", raw_output="r", model_used="some-untracked-model", provider_used="anthropic",
                usage_json={"input_tokens": 100, "output_tokens": 50},
            )
        )

        execution_row = session.get(m.SpecialistExecutionModel, priced_execution.id)
        execution_row.started_at = datetime(2026, 3, 15, 0, 0, 0)
        session.flush()

    metrics = compute_project_metrics(project.slug, pricing_table=pricing_table)

    assert metrics.total_cost_usd == 18.0
    assert metrics.cost_by_specialist_usd == {"software-engineer": 18.0}
    assert metrics.cost_by_month_usd == {"2026-03": 18.0}
    assert list(metrics.cost_by_demand_usd.values()) == [18.0]
    assert metrics.priced_call_count == 1
    assert metrics.unpriced_call_count == 1
    assert metrics.cache_hit_rate == 0.0  # the one priced call had no cache_read_tokens
