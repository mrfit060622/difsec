---
titulo: "Demand.business_notes: human-authored business context, editable at any time"
status: Implemented
date: 2026-09-19
---

# ADR-0031 — `Demand.business_notes`: Human-Authored Business Context

**Scope:** DifSec (`domain/entities.py`, `infrastructure/db/models.py`, one Alembic migration,
`infrastructure/db/repositories.py`, `domain/ports.py`, `application/demand_service.py`,
`application/correction_service.py`, `infrastructure/llm/prompt_builder.py`,
`interface/api/schemas.py`, `interface/api/routes_demands.py`, frontend)
**Status:** Implemented (2026-09-19)
**Date:** 2026-09-19

## Context

User-reported need: a demand (the BMG "Faixas de Renda" flow) has a business rule the Committee
has no way to know about on its own — the flag/apontamento is *expected* to cover both the main
person and a related one; that's not a defect to fix. Nothing in the pipeline let a human record
that kind of standing business context on a demand, at any point in its lifecycle, in a way that
would actually reach the AI's analysis.

## Decision 1 — A dedicated field, not the approval justification

`approve_and_resume_demand`/`reject_demand` already collect a `justification`, but that only
exists at decision time, on one specific round, and never propagates to a future correction of the
same work. `Demand.business_notes` is instead its own nullable field, editable via
`PATCH .../demands/{id}/business-notes` regardless of demand status — no approval workflow, no
state check, since it's context, not a decision. `application/demand_service.py:set_business_notes`
treats an empty/whitespace value as clearing the note (stored as `None`), not as persisting an
empty string.

## Decision 2 — Same reach as `origin_context`, same "never routing" rule

`infrastructure/llm/prompt_builder.py`'s new `_business_notes_block()` helper appends
`business_notes` to `user_message` in both `build_specialist_prompt` and `build_committee_prompt`
(never the cacheable prefix — it's per-demand content, same reasoning as `origin_context`, ADR-0029
Decision 1), framed explicitly as "confirmed by a human, treat as fact, not something to
question" — the whole point is that a real business rule doesn't get re-litigated by the AI every
round.

## Decision 3 — Propagates into a correction's origin context

`correction_service.py:build_origin_context` now includes the origin demand's `business_notes` (if
set) alongside its prior committee findings, so a business rule recorded on a demand survives the
handoff into any future correction of that same work — exactly the scenario that prompted this
feature: a correction re-reviewing the BMG diff must inherit "this dual-person coverage is
intentional" automatically, not require re-explaining it by hand every time.

## Consequences

- Additive to the schema: one nullable `observacoes_negocio` column on `demandas`, one new
  `Demand` field. Every existing demand has `business_notes=None` — zero behavior change until a
  human writes one.
- `DemandRepository.update_business_notes` is a plain update-in-place (no new terminal state, no
  audit-trail row) — this is mutable context, not a decision, so it doesn't need the same
  immutable-ledger treatment ADR-0009's Auditor findings or ADR-0023's approval fields get.

## Explicitly rejected / deferred

- **Reusing the approve/reject `justification` field.** Rejected — see Decision 1: it only exists
  at decision time and doesn't propagate to future corrections.
- **A full edit history for business_notes (who changed it, when, from what).** Deferred — the
  current single-value field matches what was asked for; revisit only if losing the previous value
  on overwrite becomes a real problem.
