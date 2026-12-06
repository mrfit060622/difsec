---
titulo: "AI cost-orchestration, Etapa A — per-call token/cost observability"
status: Implemented
date: 2026-08-22
---

# ADR-0017 — AI Cost Orchestration, Etapa A: Observability

**Scope:** PsyCortex (new `domain/cost.py`, `domain/entities.py:SpecialistExecution.provider_used`,
`domain/ports.py:CompletionResult.provider`, `infrastructure/llm/model_pricing.yaml` +
`pricing_loader.py`, `infrastructure/db/models.py` column + migration `65f9d6ed3c09`,
`container.py:get_model_pricing`, both real `AIProvider` implementations,
`application/metrics_service.py`, `metrics.html.j2`)
**Status:** Implemented (2026-08-22)
**Date:** 2026-08-22

## Context

The next planned work (KYC/legacy vertical content, more specialists, more frequent Committee
convocation, a more active proactive Auditor) increases real LLM call volume. The user's own
framing: optimizing cost *after* usage has already scaled is more expensive and riskier than
optimizing before. This ADR is Etapa A of a five-step cost-orchestration sequence (A: observability,
B: prompt caching, C: model-tier routing, D: selective Committee triage, E: Batch API for the
Auditor) — everything downstream needs a way to measure whether it actually reduced cost, so
observability has to land first, with nothing else built on top of it yet.

`SpecialistExecution` already persisted `usage_json` (input/output tokens) and `model_used` — the
gap was: no explicit provider attribution, no cache-hit signal, and no cost figure anywhere,
reactive or aggregate.

## Decision 1 — Provider is self-reported by each `AIProvider`, never inferred from a model string

`domain/ports.py:CompletionResult` gains a `provider: str` field. `AnthropicProvider`/
`OpenAIProvider` each hardcode their own literal (`"anthropic"`/`"openai"`) in the one file each is
already the sole owner of importing their SDK — no new file anywhere else ever guesses a provider
from a model name pattern. This is what "never couple cost logic to a specific provider" means in
practice: `domain/cost.py`'s `estimate_cost_usd` takes a plain `(provider, model)`-keyed
`ModelPricing` lookup and has no branch on which provider it is.

`CompletionResult.provider` defaults to `"unspecified"` — a pragmatic concession, not a hidden
gap: 9 test files across `tests/` construct `CompletionResult` directly with their own local
fake/scripted `AIProvider`, none of which test cost tracking; giving the field a default avoided
touching all 9 for a value they don't assert on, consistent with this codebase's own
smallest-diff discipline (`projects/default/skills/development/smallest-diff.yaml`). Both real
implementations always set it explicitly — `"unspecified"` should never appear in a real
`SpecialistExecution` row.

## Decision 2 — Cost is computed on demand from persisted raw facts, never persisted itself

`SpecialistExecution` gained one new column, `provider_used` — a fact, persisted alongside the
already-existing `usage_json` (extended to always include `cache_write_tokens`/`cache_read_tokens`,
normalized to 0 when a call didn't use caching, instead of the key being absent). No
`estimated_cost_usd` column was added. Cost is computed at read time, in
`application/metrics_service.py`, from `(usage_json, provider_used, model_used)` against the
*current* price table — so correcting a stale number in `model_pricing.yaml` retroactively
corrects every historical report instead of leaving old rows permanently wrong. This trades away
"exact cost as of the moment the call was made" for "always consistent with the latest known
price" — acceptable because the whole mechanism is explicitly an estimate (dashboard label: "AI
cost (estimated)"), never a billing reconciliation against a provider invoice.

A `(provider, model)` pair with no price-table entry returns `None` from `estimate_cost_usd`, not
`0.0` — same "never coerce missing enrichment data to a default" contract
`SpecialistExecution.confidence` already follows (ADR-0009). `ProjectMetrics.unpriced_call_count`
surfaces how many calls were excluded, so `total_cost_usd` is never mistaken for a complete figure
when price-table coverage is partial.

## Decision 3 — Pricing is a plain YAML file, not a table in the app database or a new port

`infrastructure/llm/model_pricing.yaml`, loaded once (`lru_cache`) via `container.py:get_model_pricing()`.
Considered and rejected: a `PricingRepository`-style Protocol/port. Pricing is read-only
configuration with exactly one real source (the file) and no swappable-implementation story the
rest of this codebase's ports exist for (compare `AIProvider`, which has two real implementations;
pricing has none) — a port here would be exactly the kind of abstraction-without-a-second-consumer
ADR-0008 already rejected once. It lives under `infrastructure/llm/` (not `projects/<slug>/`)
because pricing is platform-wide, identical across every tenant project, unlike specialists/
playbooks/skills, which are genuinely per-project data.

**The shipped price numbers are explicitly flagged as placeholders** in the file's own header
comment — filled in from general knowledge of each provider's pricing tiers, not a live lookup
against Anthropic's/OpenAI's current pricing pages. Verify them before trusting the dashboard's
dollar figures for real budgeting decisions.

## Decision 4 — Metrics extend the existing `/projects/{slug}/metrics` page, no new route

`ProjectMetrics` gained `total_cost_usd`, `cost_by_specialist_usd`, `cost_by_month_usd`,
`cost_by_demand_usd`, `cache_hit_rate`, `priced_call_count`, `unpriced_call_count` — computed in
the same `compute_project_metrics` pass that already iterates every `PipelineRun`/
`PipelineStage`/`CommitteeDecision` for the existing timing/approval-rate metrics, adding one more
`pipelines.list_executions_for_run(run.id)` loop per run rather than a second full pass. Scoped to
demand-driven pipeline executions only (`pipeline_stage_id`-linked) — Auditor proactive-scan
executions (`audit_run_id`-linked) are deliberately excluded from this first cut, matching the
user's own framing ("custo total por demanda... por specialist... por mês", all demand-centric);
folding Auditor cost in is a natural follow-up, not built speculatively here.

`compute_project_metrics(project_slug, pricing_table=None)` accepts an optional pricing table
purely for test determinism (`tests/unit/test_metrics_service.py` injects a fixed table instead of
depending on the real, editable YAML); the one production call site
(`routes_dashboard.py:project_metrics`) is unchanged and always gets the configured table.

## Consequences

- Additive only: one new column + migration (`65f9d6ed3c09`), one new domain module, one new
  infrastructure loader + data file, one `container.py` accessor, two provider files touched for
  `provider`/cache-field normalization, `specialist_runner.py` touched for one new assignment,
  `metrics_service.py` extended, `metrics.html.j2` extended. No existing route, port, or table
  signature changed in an incompatible way.
- `tests/unit/test_ai_providers.py`'s shape assertion updated to the new 4-key `usage` dict and a
  `provider` check — a deliberate, expected break of the old 2-key assertion, not a regression.
  New: `tests/unit/test_cost.py`, `tests/unit/test_pricing_loader.py`, one new case in
  `tests/unit/test_metrics_service.py`.
- Cache-field capture (`cache_write_tokens`/`cache_read_tokens`) is wired end-to-end now even
  though nothing yet requests caching (Etapa B) — Anthropic/OpenAI both report these fields as 0
  when unused, so this ADR's tests already prove the plumbing is correct; Etapa B's own job is
  only to start sending `cache_control` and verify the numbers actually move.

## Explicitly out of scope (belongs to a later Etapa, or was rejected)

- **Prompt caching itself** (Etapa B) — this ADR only makes the cache-hit signal observable.
- **Model-tier routing, selective Committee triage, Batch API** (Etapas C/D/E) — all depend on
  this observability existing first to measure their effect; none started.
- **Auditor (proactive scan) cost in the dashboard** — same executions table, different scope
  (`audit_run_id` vs `pipeline_stage_id`); a real follow-up, not built speculatively.
- **A `PricingRepository` port / pricing stored in the app DB.** Rejected — see Decision 3.
- **Persisting `estimated_cost_usd` on `SpecialistExecution`.** Rejected — see Decision 2.
