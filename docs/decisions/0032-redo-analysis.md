---
titulo: "Refazer análise: discard-and-reprocess for a demand an infrastructure failure impacted"
status: Implemented
date: 2026-09-20
---

# ADR-0032 — "Refazer Análise": Discard-and-Reprocess

**Scope:** DifSec (`infrastructure/db/repositories.py`, `domain/ports.py`,
`application/demand_service.py`, `interface/api/routes_demands.py`, frontend trace view)
**Status:** Implemented (2026-09-20)
**Date:** 2026-09-20

## Context

Recurring failure mode observed live (demands 5, 8, 10): `AI_PROVIDER=claude_bridge` intermittently
500s mid-round — a `Not logged in` bridge auth lapse once, a shared Claude Code account usage-limit
blip another time. `specialist_runner.execute_and_persist` already degrades each failed call to a
FAILED `SpecialistExecution` gracefully (never crashes the pipeline), but the *consolidated verdict*
still comes out of `committee_service._consolidate` from those failure-fallback individual verdicts
— reads as a real `necessita_ajustes`, but is actually empty/meaningless (no `justification`, a
generic "call failed" `findings` string). Recovering from this previously required a human (in
practice, me) to hand-write a cascading `DELETE` across ~10 tables to clean up before resubmitting
— exactly the kind of recovery a product feature should offer instead of a one-off script.

## Decision — Wipe the run and everything derived from it, keep the demand's own content

`application/demand_service.py:redo_analysis` deletes the demand's `PipelineRun` (cascading to its
stages, specialist executions and committee decisions via the new
`PipelineRepository.delete_run`), plus everything downstream that a full completion would have
produced (documents, knowledge entries/technical decisions/researched components, the Mentor's
learning-history entry, any Modo Mentor review) — then resets `Demand.status` to `PENDING`. The
demand's own row — title, description, `origin_context`, `business_notes`, `origin_demand_id` — is
never touched. The API route (`POST .../demands/{id}/redo`) then dispatches
`run_pipeline_for_demand` as a background task, the exact same function every other submission path
already uses — reprocessing is a completely ordinary run, not a special code path.

Deliberately **not gated on proving a failure actually happened**: a human judging the round's
conclusion unreliable is reason enough. The backend only blocks `pending`/`running` (an active
background task would race a concurrent redo). The UI is expected to surface the action prominently
when it can detect a likely-broken round (a `FAILED` `SpecialistExecution` in the trace), but that's
a presentation choice, not a precondition the backend enforces.

## Consequences

- Five new repository methods (`PipelineRepository.delete_run`,
  `KnowledgeRepository.delete_for_demand`, `MentorRepository.delete_for_source_demand`,
  `MentorReviewRepository.delete_for_demand`, `DocumentRepository.delete_documents_for_demand`),
  all additive — no schema change, no changes to any existing method.
- `MentorReviewModel.uq_mentor_review_demand`'s unique constraint is exactly why
  `MentorReviewRepository.delete_for_demand` has to run before a redo that completes again:
  without it, a second Modo Mentor review for the same demand would violate the constraint instead
  of regenerating cleanly.
- No new endpoint validates "was this round actually broken" — `POST .../demands/{id}/redo` is
  available on any demand not currently pending/running, same permissiveness as a human manually
  deciding to redo work they don't trust.

## Explicitly rejected / deferred

- **Gating redo on detected failure (e.g., require at least one FAILED SpecialistExecution).**
  Rejected — see Decision: a human's judgment that a round is unreliable doesn't always leave a
  clean-cut FAILED row (e.g., a verdict from real-but-generic AI output the human simply doesn't
  trust) and the backend has no way to distinguish "definitely broken" from "human judgment call"
  well enough to gate on it.
- **Retrying only the failed specialists in place, keeping the successful ones.** A more surgical
  (and more efficient) alternative, deferred: it requires knowing which specific executions failed
  and re-threading them back into a partial committee round, materially more complex than a clean
  discard-and-restart, and this failure mode is intermittent/rare enough that reprocessing the whole
  (usually small) roster again is an acceptable cost.
