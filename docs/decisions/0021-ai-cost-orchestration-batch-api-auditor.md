---
titulo: "AI cost-orchestration, Etapa E — Batch API for the proactive Auditor"
status: Implemented
date: 2026-08-22
---

# ADR-0021 — AI Cost Orchestration, Etapa E: Batch API for the Auditor

**Scope:** PsyCortex (`domain/ports.py:BatchCompletionRequest/BatchJob/BatchAIProvider`,
`domain/cost.py` batch fields + `via_batch` param, `domain/entities.py:SpecialistExecution.via_batch`,
`infrastructure/llm/model_pricing.yaml` batch fields, `infrastructure/llm/anthropic_provider.py`
(`submit_batch`/`poll_batch`/`fetch_batch_results`), `application/specialist_runner.py:BatchItem`/
`execute_batch_and_persist`, `application/audit_service.py` (batch-then-sync-fallback flow,
`compute_audit_cost_summary`), migration `da3d6b9b7760`, `config.py` timeout settings,
`audit_run_detail.html.j2`)
**Status:** Implemented (2026-08-22) — design proposed and confirmed with the user (timeout value,
OpenAI scoped out) before any code was written, per their explicit instruction for this Etapa.
**Date:** 2026-08-22

## Context

Etapas A-D all optimize the *reactive* path (a demand's specialist_execution/Committee calls),
which genuinely needs a fast, synchronous response. The proactive Auditor
(`application/audit_service.py:run_audit`) is different: it already runs as a FastAPI
`BackgroundTasks` job (`interface/api/routes_audits.py`), so nothing is waiting on it in real
time — a full repository scan has no urgency a human is watching for. This is exactly the shape
a provider's Batch API is priced for (Anthropic: ~50% off input/output rates, in exchange for
asynchronous processing instead of an immediate response) and the shape this Etapa targets,
per the user's own framing: "reativo fica síncrono... proativo passa a usar Batch API onde o
provider ativo suportar."

## Decision 0 — Design confirmed with the user before implementation

Two points were explicitly proposed and confirmed before writing any code (this Etapa's blast
radius — a genuinely new async lifecycle, a new Protocol, a new pricing dimension — warranted it,
same discipline as Etapas C/D):
1. **Only Anthropic gets a real Batch API implementation.** OpenAI's Batch API needs file
   upload/create-batch-referencing-the-file/poll/download-output-file — a meaningfully different
   mechanic from Anthropic's direct list-of-requests submission, and a disproportionate lift for
   this Etapa. `OpenAIProvider` doesn't implement `BatchAIProvider` at all; when
   `AI_PROVIDER=openai`, the Auditor always uses the synchronous path — documented here, not
   simulated, same honesty precedent ADR-0018 set for OpenAI's lack of explicit cache control.
2. **5-minute poll timeout**, after which `run_audit` falls back to synchronous execution for
   whatever the batch didn't finish in time — see Decision 2.

## Decision 1 — `BatchAIProvider`: an optional, structurally-checked capability, not a new base Protocol

`domain/ports.py` gains `BatchCompletionRequest` (one request + a caller-assigned `custom_id`),
`BatchJob` (`batch_id` + a free-string `status`, "ended" being the only value callers act on —
kept a plain string rather than an enum since exactly one provider implements this), and
`BatchAIProvider` — a `@runtime_checkable` `Protocol` with `submit_batch`/`poll_batch`/
`fetch_batch_results`, checked via `isinstance(ai_provider, BatchAIProvider)` at the one call site
that cares (`audit_service.run_audit`). Not folded into `AIProvider` itself: that would force
`OpenAIProvider` to either fake support it doesn't have or raise `NotImplementedError`, both worse
than a provider simply not satisfying an optional Protocol. `fetch_batch_results` returns
`dict[custom_id, CompletionResult | None]` — `None` for any individual item that errored/expired/
canceled, so one bad item in a batch never discards its siblings' real results.

## Decision 2 — Batch-then-sync-fallback, with a bounded timeout, not a truly resumable async job

`application/specialist_runner.py:execute_batch_and_persist` submits every roster item as ONE
batch, then polls (`time.sleep` in a loop — `run_audit` already runs in a background thread, so
blocking it is acceptable) until the provider reports `"ended"` or `Settings.
audit_batch_poll_timeout_seconds` (default 300s / 5 minutes, confirmed with the user) elapses,
whichever first. **On timeout, it returns `None` — persisting nothing** — and
`audit_service.run_audit` falls back to `execute_and_persist` per specialist that doesn't already
have a batch-completed execution. This is a deliberate simplification against a "properly"
resumable async system (persist the `batch_id`, let a human/cron check back on it later, survive a
process restart mid-wait): simpler to build and reason about, at the cost of a batch that
genuinely takes longer than 5 minutes being wasted (the audit still completes, just via the more
expensive synchronous path instead). Flagged as a known trade-off, not hidden — see Consequences
for what real timing suggests about how often this actually bites.

A per-item batch failure (errored/canceled/expired) is persisted as a `FAILED`
`SpecialistExecution`, exactly like a synchronous call failure — never fails the whole run.

## Decision 3 — `via_batch` is a persisted fact; batch cost is derived, same pattern as ADR-0017

`SpecialistExecution.via_batch: bool` (migration `da3d6b9b7760`, `server_default='0'`) records
which execution mechanism actually ran — set only by `execute_batch_and_persist`, never by
`execute_and_persist`. `domain/cost.py:ModelPricing` gained
`batch_input_price_per_million_tokens`/`batch_output_price_per_million_tokens`, defaulting to
`None` (not `0.0`, unlike the cache-price fields) — a model with no configured batch price must
never be estimated as free-via-batch. `estimate_cost_usd(..., via_batch=True)` swaps only the
input/output rate; cache pricing isn't modeled for batch requests at all (a known, stated
simplification — this codebase doesn't send batch requests through prompt caching yet, and
Anthropic's own interaction between the two features wasn't verified for this Etapa).

`model_pricing.yaml`'s `batch_input`/`batch_output` values — carried as inert comments since
ADR-0019's follow-up note anticipated exactly this Etapa — are now live schema fields for every
model, Anthropic and OpenAI alike (OpenAI's are unused today since `OpenAIProvider` doesn't
implement `BatchAIProvider`, but recorded for completeness/future wiring rather than withheld).

## Decision 4 — "Missed savings" surfaces on the audit run detail page, not `/projects/{slug}/metrics`

`application/audit_service.py:compute_audit_cost_summary(run_id)` — new, audit-scoped, mirrors
`metrics_service.py`'s demand-scoped cost aggregation (ADR-0017) but reads
`PipelineRepository.list_executions_for_audit_run` instead of `list_executions_for_run`, since
`/projects/{slug}/metrics` is explicitly scoped to `pipeline_stage_id`-linked executions only
(ADR-0017 Decision 4) and was never going to cover audit runs without conflating two different
scopes. For every priced synchronous call, it computes what that same call would have cost at
batch rates (`estimate_cost_usd(..., via_batch=True)`) and sums the delta as
`missed_batch_savings_usd` — directly answering the user's own framing: "para eu saber quanto está
sendo perdido por não ter batch disponível." Rendered on `audit_run_detail.html.j2` (existing
page, extended — not a new route).

## Consequences

- Additive: new Protocol + 2 dataclasses in `domain/ports.py`, 2 new `ModelPricing` fields + a
  keyword-only `via_batch` param on `estimate_cost_usd` (default `False`, no existing call site
  changed), one new column + migration, `AnthropicProvider` extended (not replaced) with 3 new
  methods sharing its existing `_build_system_param`/message-extraction logic, one new
  `application/specialist_runner.py` function + dataclass, `audit_service.run_audit` restructured
  around an `isinstance` gate but with the exact same observable behavior when the gate is False
  (confirmed by every pre-existing `test_audit_service.py` case passing unmodified).
- New tests: 3 cases in `tests/unit/test_cost.py` (batch rate selection, sync rate unaffected,
  `None` when unconfigured), 2 in `tests/unit/test_pricing_loader.py`, 4 in
  `tests/unit/test_ai_providers.py` (submit/poll/fetch against a fake `messages.batches` client,
  including cache-prefix passthrough into batch params), 5 in new
  `tests/integration/test_specialist_runner_batch.py` (persist-per-item, per-item failure
  isolation, polling loop, real timeout-and-return-None), 4 in `tests/integration/
  test_audit_service.py` (batch path taken when supported, sync fallback on timeout, sync path
  when unsupported, cost-summary missed-savings arithmetic). Full suite: 138 passed, 3 skipped
  (same pre-existing Neo4j pair).
- **Validated against the real Anthropic Batch API** (2026-08-22, same day) — submitted a 2-request
  batch via the actual `AnthropicProvider.submit_batch`, polled every 5s via `poll_batch`, fetched
  via `fetch_batch_results`: both items decoded correctly (`text`, `usage`, `provider="anthropic"`),
  and the raw response's own `usage.service_tier` field read back `"batch"` — independent
  confirmation from Anthropic's side that the request actually took the batch-priced path, not a
  silent fallback. **Real timing: ~70 seconds for 2 trivial requests to reach `"ended"`** — well
  inside the 5-minute default timeout for a small audit roster, but a concrete data point that
  batch latency is real even for the smallest possible batch, not merely a theoretical 24h-SLA
  concern; worth re-measuring if `audit_roster` grows substantially larger than today's 4-5
  specialists.

## Explicitly out of scope (rejected or deferred)

- **OpenAI Batch API.** Rejected for this Etapa — see Decision 0. A real follow-up only if OpenAI
  becomes the primary provider and the cost case is demonstrated, not built speculatively.
- **A truly resumable async batch job** (persisted `batch_id`, checked back on later, survives a
  process restart). Rejected — see Decision 2; the bounded-timeout-then-sync-fallback is simpler
  and, per the real timing measured above, likely sufficient for today's roster sizes.
- **Batch pricing interaction with prompt caching** (Etapa B). Not modeled — see Decision 3.
- **Batch API for the reactive path** (specialist_execution/Committee). Explicitly out of scope by
  the user's own framing — that path needs a fast response, batch is the wrong tool for it.
