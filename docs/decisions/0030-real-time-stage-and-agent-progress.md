---
titulo: "Real-time esteira: per-stage RUNNING commit + per-agent execution commit + clickable detail"
status: Implemented
date: 2026-09-19
---

# ADR-0030 — Real-Time Esteira: Stage/Agent Progress + Clickable Detail

**Scope:** DifSec (`application/pipeline_orchestrator.py`, `application/specialist_runner.py`,
`application/committee_service.py`, `infrastructure/db/repositories.py`, `domain/ports.py`,
`tests/integration/test_per_stage_commit_visibility.py`, frontend `StageTimeline.tsx`,
`DemandDetailPage.tsx`)
**Status:** Implemented (2026-09-19)
**Date:** 2026-09-19

## Context

The frontend esteira (`StageTimeline.tsx`) pulses a stage's dot when its status is `running`, but
every `_run_*_stage` function in `pipeline_orchestrator.py` created its `PipelineStage` row at the
(dataclass) default status — `pending` — and only ever flipped it straight to `completed`/`failed`
via `finish_stage()`, committed once at the very end. User-reported: the esteira never showed a
stage as actually in progress; it looked stuck on `pending` (indistinguishable from a stage that
hadn't started) for the entire duration of real work, then jumped straight to `completed`.

The same problem existed one level deeper: `specialist_runner.py:execute_and_persist` built its
`SpecialistExecution` row with `status=RUNNING` in memory, but never persisted it until *after* the
provider call resolved (success or failure) — `pipeline_repo.create_execution()` was the only
persistence call, done once, with the final status already known. Even after fixing stage-level
status, a round with several sequential specialists (`_run_specialist_execution_stage`'s and
`committee_service.convene`'s loops, one provider call at a time, no concurrency) would still show
only "specialist_execution is running" with no visibility into which specific agent, or how many
of N had finished.

The user separately asked for the esteira to be clickable — opening an inline detail view (not a
new window) showing the stage and, where applicable, which agent(s) are involved and the routing
decision.

## Decision 1 — Every stage transitions through a persisted, committed RUNNING state

Each of the 7 `_run_*_stage` functions now constructs its `PipelineStage` with
`status=StageStatus.RUNNING` and calls `deps.commit()` immediately after `create_stage()`, before
doing any work — making `running` durable and visible to any other DB connection (the trace
endpoint) for the stage's whole duration, not just its `pending`/`completed` bookends. The existing
`finish_stage()` + `deps.commit()` at the end is unchanged.

## Decision 2 — `execute_and_persist` optionally commits twice: on entry and on resolution

A new optional `commit: Callable[[], None] | None = None` parameter (threaded through
`run_specialist` and `committee_service._run_committee_member`/`convene`) makes
`execute_and_persist` insert the execution row as `RUNNING` (empty output) *and commit* before
calling the provider, then update the same row via a new `PipelineRepository.finish_execution()`
method (update-in-place, not a second insert) and commit again once the call resolves. `commit`
defaults to `None`, preserving the original single-insert-at-the-end behavior for every caller that
doesn't pass it (`audit_service.py`, `mentor_service.py`, `mentor_review_service.py`,
`triage_service.py` — single-call or proactive-scan paths with no benefit from the finer
granularity, left unchanged to keep the change's blast radius to the two loops the user actually
reported: `_run_specialist_execution_stage` and `_run_committee_stage`).

Rejected alternative: commit once per specialist inside `pipeline_orchestrator.py`'s loops, without
touching `specialist_runner.py`. Rejected because the *currently in-flight* agent (the one the user
explicitly asked to see — "rodando agora: X") is never visible that way: a single commit after
`execution.append()` only reveals an agent once it has already finished, never while its call is
still in progress.

## Decision 3 — Frontend: clickable stage dot, inline accordion panel, one open at a time

`StageTimeline` tracks `expandedType` (a single stage type, or none) and renders `StageDetailPanel`
directly beneath the esteira row when a stage with a real `PipelineStage` row is clicked — no modal,
no new window, matching the user's own framing ("abrir uma abinha"). Clicking the already-expanded
stage collapses it; clicking a different one switches. The panel shows status/timing/error always,
`stage.output_json.selected_specialist_keys` for `routing`, and — for `specialist_execution` and
`committee` (the two stage types that run one or more agents sequentially) — every
`SpecialistExecution` whose `pipeline_stage_id` matches, each with a spinner while `status===
"running"`, matching Decision 2's now-real-time data.

Rejected alternatives: a modal dialog (loses page context, the app already has one for deployments
but this is a different, lighter-weight interaction) and a side drawer (a new component pattern for
one feature, no other screen in this app uses one). The accordion reuses the same "conditional card
appears inline" idiom `DecisionActionsCard`/`PausedCard` already established on this same page.

## Consequences

- No schema change — `finish_execution` only updates existing columns; `status=RUNNING` at stage
  creation uses the existing `status` column with a value it already supported.
- More DB round-trips per demand: two extra commits per stage (7 stages → 14), plus one extra
  commit per specialist/committee-member call (entry + exit, where before there was one at the very
  end of the whole round). Negligible against calls that take 1-4 minutes each through either
  provider.
- `tests/integration/test_per_stage_commit_visibility.py`'s existing regression test needed
  updating: it now correctly expects `specialist_execution` itself (as `RUNNING`) to be visible by
  the time the first specialist's provider call happens, not just `intake`/`routing`. A new test in
  the same file (`test_each_specialist_execution_is_visible_as_soon_as_it_finishes_not_batched`)
  covers Decision 2 directly: the second of two sequential specialists sees the first one's
  execution already `COMPLETED` in a separate session.

## Explicitly rejected / deferred

- **Extending per-call commit to audit/mentor/triage paths.** Deferred — those are single-call or
  proactive-scan flows with no round-of-many-agents shape, so the granularity wouldn't change what
  a user actually sees; revisit only if a similar complaint shows up there.
- **True concurrency (running specialists in parallel).** A separate, larger lever for the same
  "slow with many agents" family of complaints, explicitly out of scope here (see ADR-0029's own
  "explicitly rejected" section) — this ADR only makes *sequential* progress observable in real
  time, it doesn't make the round itself faster.
