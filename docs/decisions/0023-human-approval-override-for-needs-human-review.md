---
titulo: "Human-approval override for demands stuck in NEEDS_HUMAN_REVIEW"
status: Implemented
date: 2026-09-18
---

# ADR-0023 — Human-Approval Override for `NEEDS_HUMAN_REVIEW`

**Scope:** PsyCortex (`pipeline_orchestrator.py`, `demand_service.py`, `domain/entities.py`,
`infrastructure/db/models.py`, one Alembic migration, `routes_demands.py`, frontend trace view)
**Status:** Implemented (2026-09-18)
**Date:** 2026-09-18

## Context

`run_demand_pipeline` (pipeline_orchestrator.py) sends a demand to `DemandStatus.NEEDS_HUMAN_REVIEW`
when the Committee's round cap is reached with a still-blocking consolidated verdict
(`necessita_ajustes`/`reprovado`). Until this change, that was a genuine dead end: no route, no
script, nothing anywhere in the codebase ever transitioned a demand out of that state. Two
concrete, user-reported consequences: the demand never produced documentation, a knowledge-graph
episode, or Modo Mentor's daily study document (all three only run after a non-blocking verdict —
see `run_demand_pipeline`'s stage sequence), and there was no way to actually act on "needs human
review" short of resubmitting the demand from scratch.

## Decision 1 — Approval resumes the pipeline to completion, not a plain acknowledgment

Approving runs exactly the three stages a blocking verdict skipped — documentation ->
knowledge_registration -> mentor — using the same round's specialist executions, as if the
Committee itself had produced a non-blocking verdict. Rejected alternative: a "mark reviewed,
stop here" button that closes the loop without generating any artifact. That would leave the
"não gera o estudo" complaint unresolved and produce a two-tier body of demands (some with full
documentation/knowledge/mentor output, some permanently without) for no reason connected to the
actual content of the delivery — the override is about the verdict, not about withholding the
platform's own downstream stages from a demand a human has now accepted.

## Decision 2 — The override attaches to the specific committee round, not the demand or run

`aprovado_por`/`justificativa_aprovacao`/`aprovado_em` are three new nullable columns on
`decisoes_comite` (`CommitteeDecision`), set only on the last round's decision — the one that
actually caused the block. This directly answers the user's own framing ("a aprovação precisa
estar vinculada à etapa em que o problema se encontra"): the trace view can show the override
right next to the round it overrides, not as a disconnected demand-level flag. A demand-level or
run-level field was considered and rejected — it would have no natural place to live once a
demand has multiple committee rounds, and would lose the "which specific verdict was overridden"
context the round-scoped field keeps for free.

## Decision 3 — Justification is required, never optional

Matches this codebase's existing traceability posture (the Auditor's immutable decision ledger,
ADR-0009; per-stage commits for a durable audit trail, ADR-0001). `approve_and_resume_demand`
and the request schema both reject an empty `approved_by`/`justification` before anything is
written — an override with no recorded reason would be a silent, unauditable hole in a system
whose entire value proposition is traceability.

## Decision 4 — Resolved from the last `specialist_execution` stage, not re-run

Resuming reuses the specialist executions and committee decision already on file for the last
round (`list_stages` filtered to `StageType.SPECIALIST_EXECUTION`, max `round_number`) — it never
re-invokes the specialists or the Committee. The override is a human decision about an already-
produced result, not a request for a new one; re-running would also silently cost another full
round of LLM calls for a decision a human has just finished making manually.

## Consequences

- Additive only: three nullable columns, one new `PipelineRepository` method
  (`approve_committee_decision`), one new orchestrator function (`resume_after_human_approval`),
  one new endpoint (`POST /api/projects/{slug}/demands/{id}/approve`, 409 if the demand isn't
  actually awaiting review). No existing pipeline behavior changes — every demand that already
  completes or fails normally is unaffected.
- `interface/api/routes_demands.py:approve_demand` validates synchronously (404/409 fail fast)
  and dispatches the actual resume as a `BackgroundTasks` job, the same pattern demand submission
  already uses — the request doesn't block on the mentor stage's LLM call.
- `demand_service._build_pipeline_deps` is a small extraction shared by `run_pipeline_for_demand`
  and the new `approve_and_resume_demand` — both need the identical dependency bundle.

## Explicitly rejected / deferred

- **Plain "mark reviewed" without resuming the pipeline.** Rejected — see Decision 1.
- **Per-user accounts / auth-derived approver identity.** Out of scope — this platform has no
  login (ADR-0015: one shared credential per deployment), so `approved_by` is free text, the same
  trust model `Demand.submitted_by` already uses.
- **Re-running the Committee instead of overriding it.** Rejected — see Decision 4.
