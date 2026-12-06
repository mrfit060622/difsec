---
titulo: "Per-stage commit for pipeline runs"
status: Accepted
date: 2026-07-29
---

# ADR-0001 — Per-Stage Commit for Pipeline Runs

**Scope:** PsyCortex (engineering — the platform's own runtime, not generated project documentation)
**Status:** Accepted
**Date:** 2026-07-29

## Context

`demand_service.run_pipeline_for_demand` originally wrapped the entire multi-stage,
multi-LLM-call pipeline execution (`intake` → `routing` → N rounds of `specialist_execution`/
`committee` → `documentation` → `knowledge_registration` → `mentor` → `completion`) in a single
SQLAlchemy `session_scope()` that only committed once, after the whole run finished.

This had three consequences, discovered during a continuous-improvement review of the codebase:

1. **No real-time visibility.** The dashboard and trace API read via separate DB sessions/requests.
   Since nothing committed until the very end, a demand appeared with zero pipeline stages for
   its entire (potentially multi-minute) run, then all stages appeared at once — directly
   undermining the "visualizar o funcionamento da plataforma" goal the dashboard exists for.
2. **Concurrency risk.** SQLite allows one writer at a time. Holding one open write transaction
   for the full wall-clock duration of a multi-LLM-call pipeline run would serialize or fail
   concurrent demand processing ("database is locked") once more than one demand is submitted
   around the same time — a direct risk to the stated goal of serving many teams' demands.
3. **A real correctness bug.** On an unhandled exception, `run_pipeline_for_demand` tried to
   record `DemandStatus.FAILED` and then re-raised. Because that status update was only flushed
   (not committed) within the same transaction, re-raising caused `session_scope`'s exception
   handler to roll it back — the very state meant to record the failure was silently undone,
   leaving the demand stuck showing `running` forever.

## Decision

Each pipeline stage now commits independently as soon as it finishes, via a `commit: Callable[[], None]`
injected into `PipelineDependencies` (bound to the owning `Session.commit`). `pipeline_orchestrator.py`
was split into one function per stage (`_run_intake_stage`, `_run_routing_stage`,
`_run_specialist_execution_stage`, `_run_committee_stage`, `_run_documentation_stage`,
`_run_knowledge_stage`, `_run_mentor_stage`), each ending with `deps.commit()`.

On an unhandled exception, `demand_service.run_pipeline_for_demand` now explicitly rolls back
only the interrupted stage's uncommitted work (`session.rollback()`), then records `FAILED` in a
transaction of its own and commits it — so recording the failure can never be undone by the
failure itself.

## Alternatives Considered

- **One transaction per stage, using a fresh `Session` each time** (rather than one long-lived
  session with mid-run commits). Rejected for the MVP: it would require passing a session
  *factory* instead of repository instances through `PipelineDependencies`, a larger structural
  change, for no behavioral benefit over committing on the existing session — SQLAlchemy sessions
  fully support multiple commits with a new transaction implicitly begun after each one.
- **Leave it as one transaction, add a background polling mechanism to fake progress on the
  dashboard.** Rejected — treats the symptom (dashboard looks stuck) without fixing the
  underlying concurrency/correctness problems (2) and (3) above.
- **Do nothing until it's observed in production.** Rejected — (3) is a silent data-integrity bug
  with no workaround once triggered (the demand is stuck permanently), and the concurrency risk
  (2) is inherent to the design, not a tail case; both are cheap to fix now and expensive to
  debug later from a single stuck demand with no diagnostic trail.

## Consequences

- Every stage's completion is durable and visible to any other DB connection immediately, not
  just at the end of a run — verified by
  `tests/integration/test_per_stage_commit_visibility.py`, which asserts a *separate* session can
  already see the `intake`/`routing` stages while the pipeline is still mid-execution.
- A demand that fails mid-pipeline keeps every stage that already completed; only the interrupted
  stage's partial work is discarded. This is more useful for debugging than an all-or-nothing
  rollback would have been.
- `PipelineDependencies.commit` is a bound method reference, not a `Committer`/`UnitOfWork`
  Protocol class — kept minimal deliberately (YAGNI): the orchestrator needs exactly one
  capability (commit-what's-pending), not a broader unit-of-work abstraction with no second
  implementation to justify it yet.

## Related Documents

- `psycortex/application/pipeline_orchestrator.py`
- `psycortex/application/demand_service.py`
- `tests/integration/test_per_stage_commit_visibility.py`
