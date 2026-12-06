---
titulo: "Correction demands: separate routing text (description) from AI context (origin_context)"
status: Implemented
date: 2026-09-19
---

# ADR-0029 — Correction Demands: Separate Routing Text from AI Context

**Scope:** DifSec (`domain/entities.py`, `infrastructure/db/models.py`, one Alembic migration,
`infrastructure/db/repositories.py`, `application/demand_service.py`,
`application/code_review_service.py`, `application/correction_service.py`,
`infrastructure/llm/prompt_builder.py`, frontend trace view)
**Status:** Implemented (2026-09-19)
**Date:** 2026-09-19

## Context

A correction demand's `description` (ADR-0028) was built by prefixing the origin's entire prior
committee opinion — summary, risks, rejected items, pending items, recommendations, human decision
— ahead of the new diff. User-reported problem: a real correction (BMG "Faixas de Renda", diff
under 40 changed lines) routed to an 8-specialist implementer roster and took ~20 minutes end to
end, against ~90 seconds for a comparable fresh demand. Root cause traced to
`specialist_selector.select_specialists` / `committee_service.determine_change_types`, both of
which keyword-match against `title + description` — a prior committee opinion covering
architecture, security, database and compliance findings in detail supplies matching keywords for
nearly every specialist's `trigger_keywords`, regardless of whether the new diff itself touches
those areas.

## Decision — `Demand.origin_context`, a field routing never reads

`description` keeps only what should drive routing and what a human reads first: the diff itself,
the trigger phrase, and (pasted mode) the analyst's own note. The origin's prior committee opinion
moves to a new nullable `Demand.origin_context` field, populated only for correction demands
(`correction_service.py:build_origin_context`, unchanged in what it produces — only where it goes).
`infrastructure/llm/prompt_builder.py` appends `origin_context` to `user_message` (never the
cacheable prefix, same per-demand-content rule as `description` itself) in both
`build_specialist_prompt` and `build_committee_prompt`, so the AI still receives the full context —
routing is the only thing that stops seeing it.

Rejected alternative: keep it in `description` and instead change `select_specialists`/
`determine_change_types` to only scan a prefix or suffix of the text. Rejected because it's
positionally fragile (a template change elsewhere silently breaks it) and because it conflates two
genuinely different purposes (`description` is "what to route + what a human reads first",
`origin_context` is "what the AI needs but a human doesn't need repeated at the top") behind one
field — the split makes each purpose independently correct instead of coupled by convention.

## Consequences

- Additive to the schema: one nullable `contexto_origem` column on `demandas`, one new `Demand`
  field. Every non-correction demand has `origin_context=None` — zero behavior change for the
  overwhelming majority of demands.
- A correction demand's implementer/committee roster now reflects the new diff's own content,
  the same way a fresh demand's does — restoring the small-roster, fast-turnaround shape ADR-0028
  intended.
- Frontend: `origin_context` renders in its own collapsible "Contexto da correção" block, kept
  visually separate from the description/diff, so a human reviewing the correction can still read
  the prior findings without them cluttering the diff view.

## Explicitly rejected / deferred

- **Scanning only a text window of `description` for routing.** Rejected — see Decision above.
- **Running specialist_execution calls in parallel to cut wall-clock time regardless of roster
  size.** A real, separate lever for the same underlying complaint (slow corrections), but out of
  scope here: it's an execution-model change (concurrency, rate limits against the bridge), not a
  content-shape one, and deserves its own review of what happens to per-stage-commit visibility
  (ADR-0001) under concurrent writes.
