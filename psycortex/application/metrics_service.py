"""Módulo 13 (Dashboard Avançado): simple project-wide aggregate metrics, computed via direct
queries over existing repositories in a single shared session — no separate metrics service or
table, per the roadmap's own recommendation for this module.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from psycortex.container import get_model_pricing, get_repository_provider
from psycortex.domain.cost import ModelPricing, estimate_cost_usd, had_cache_hit


@dataclass
class ProjectMetrics:
    demand_counts_by_status: dict[str, int] = field(default_factory=dict)
    average_pipeline_seconds: float | None = None
    average_stage_seconds: dict[str, float] = field(default_factory=dict)
    committee_first_round_approval_rate: float | None = None
    committee_first_round_total: int = 0
    # AI cost-orchestration (ADR-0017): estimated, not billed — derived on demand from each
    # SpecialistExecution's usage_json/provider_used/model_used against the current price table
    # (never persisted), so correcting a stale price in model_pricing.yaml also corrects these
    # numbers instead of leaving history wrong forever.
    total_cost_usd: float = 0.0
    cost_by_specialist_usd: dict[str, float] = field(default_factory=dict)
    cost_by_month_usd: dict[str, float] = field(default_factory=dict)
    cost_by_demand_usd: dict[str, float] = field(default_factory=dict)
    cache_hit_rate: float | None = None
    priced_call_count: int = 0
    # Calls whose (provider_used, model_used) has no entry in model_pricing.yaml — surfaced so
    # total_cost_usd is never mistaken for a complete figure when coverage is partial.
    unpriced_call_count: int = 0


def compute_project_metrics(project_slug: str, pricing_table: dict[tuple[str, str], ModelPricing] | None = None) -> ProjectMetrics | None:
    """`pricing_table` defaults to the configured price table (container.get_model_pricing) —
    overridable so tests can assert cost aggregation deterministically without depending on
    model_pricing.yaml's real, editable contents."""
    if pricing_table is None:
        pricing_table = get_model_pricing()

    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
        if project is None:
            return None

        demands = repos.demands.list_for_project(project.id)
        demand_counts_by_status = dict(Counter(str(d.status) for d in demands))
        demand_titles = {d.id: d.title for d in demands}

        pipelines = repos.pipelines
        runs = pipelines.list_runs_for_project(project.id)

        pipeline_durations = [
            (run.finished_at - run.started_at).total_seconds()
            for run in runs
            if run.started_at is not None and run.finished_at is not None
        ]
        average_pipeline_seconds = sum(pipeline_durations) / len(pipeline_durations) if pipeline_durations else None

        stage_durations: dict[str, list[float]] = {}
        approved_first_round = 0
        first_round_total = 0

        total_cost_usd = 0.0
        cost_by_specialist: dict[str, float] = {}
        cost_by_month: dict[str, float] = {}
        cost_by_demand: dict[str, float] = {}
        priced_call_count = 0
        unpriced_call_count = 0
        cache_hit_count = 0

        for run in runs:
            for stage in pipelines.list_stages(run.id):
                if stage.started_at is not None and stage.finished_at is not None:
                    stage_durations.setdefault(str(stage.stage_type), []).append((stage.finished_at - stage.started_at).total_seconds())

            for decision in pipelines.list_committee_decisions(run.id):
                # An incomplete round was never judged: neither approved nor not, so not in the rate.
                if decision.round_number != 1 or not decision.consolidated_verdict.is_judgment:
                    continue
                first_round_total += 1
                if not decision.consolidated_verdict.blocks_approval:
                    approved_first_round += 1

            for execution in pipelines.list_executions_for_run(run.id):
                pricing = pricing_table.get((execution.provider_used, execution.model_used))
                cost = estimate_cost_usd(execution.usage_json, pricing)
                if cost is None:
                    unpriced_call_count += 1
                    continue
                priced_call_count += 1
                total_cost_usd += cost
                if had_cache_hit(execution.usage_json):
                    cache_hit_count += 1

                cost_by_specialist[execution.specialist_key_snapshot] = cost_by_specialist.get(execution.specialist_key_snapshot, 0.0) + cost
                if execution.started_at is not None:
                    month_key = execution.started_at.strftime("%Y-%m")
                    cost_by_month[month_key] = cost_by_month.get(month_key, 0.0) + cost
                demand_label = f"#{run.demand_id} — {demand_titles.get(run.demand_id, '(unknown)')}"
                cost_by_demand[demand_label] = cost_by_demand.get(demand_label, 0.0) + cost

        average_stage_seconds = {stage_type: sum(durations) / len(durations) for stage_type, durations in stage_durations.items()}
        committee_first_round_approval_rate = approved_first_round / first_round_total if first_round_total else None
        cache_hit_rate = cache_hit_count / priced_call_count if priced_call_count else None

        return ProjectMetrics(
            demand_counts_by_status=demand_counts_by_status,
            average_pipeline_seconds=average_pipeline_seconds,
            average_stage_seconds=average_stage_seconds,
            committee_first_round_approval_rate=committee_first_round_approval_rate,
            committee_first_round_total=first_round_total,
            total_cost_usd=total_cost_usd,
            cost_by_specialist_usd=cost_by_specialist,
            cost_by_month_usd=cost_by_month,
            cost_by_demand_usd=cost_by_demand,
            cache_hit_rate=cache_hit_rate,
            priced_call_count=priced_call_count,
            unpriced_call_count=unpriced_call_count,
        )
