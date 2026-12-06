---
titulo: "Módulo 15 (Inteligência Evolutiva) — first slice: Committee pattern detection as human-reviewable suggestions"
status: Implemented
date: 2026-08-10
---

# ADR-0016 — Evolutionary Intelligence: Committee Pattern Suggestions

**Scope:** PsyCortex (new `domain/entities.py:EvolutionSuggestion`,
`domain/ports.py:EvolutionRepository`, `infrastructure/db/models.py:EvolutionSuggestionModel`,
`infrastructure/db/repositories.py:SqlEvolutionRepository`, new
`application/evolution_service.py`, one call site in `pipeline_orchestrator.py`, new
`/projects/{slug}/evolution` dashboard page)
**Status:** Implemented (2026-08-10)
**Date:** 2026-08-10

## Context

Módulo 15 is the last module of the 15-module roadmap (`docs/ROADMAP.md`), explicitly gated on
there being enough real Committee execution history to learn from. The roadmap's own design note
names one deliberately low-risk first case: detect a repeated pattern in `CommitteeDecision`
history (e.g. "this specialist almost always approves without reservations for this change
type") and *suggest* a `committee_convocation.yaml` adjustment — never apply it automatically.
This ADR delivers exactly that one case, nothing more, matching the YAGNI discipline every prior
module in this migration has applied (most recently ADR-0012/0013/0014: build the concrete case
that's actually named, generalize only when a second real one appears).

## Decision 1 — A dedicated `EvolutionSuggestion` entity, not a reused `TechnicalDecision`

The roadmap's own text suggested every suggestion "should become a `TechnicalDecision`... with
`scope=\"platform_self_tuning\"`". That entity requires a NOT-NULL `demand_id` FK and only
exposes `list_technical_decisions_for_demand` — no project-wide listing, no accept/dismiss review
workflow (its `status` field is `proposed | accepted | superseded`, a different lifecycle than
"a human looked at this and dismissed it"). A project-wide aggregate insight with no demand behind
it and its own review lifecycle is a different shape; forcing it into `TechnicalDecision` would
have meant a schema change (nullable `demand_id`) for something that doesn't actually fit. This
mirrors how ADR-0009/0011/0013/0014 all diverged from the roadmap's literal text once the concrete
fit was better — a documented deviation, decided with the user before implementation, not a
silent one.

## Decision 2 — Detection runs automatically (best-effort) after every Committee round, plus on demand

`analyze_committee_patterns` is pure SQL aggregation over already-persisted
`CommitteeDecision`/`IndividualVerdict` rows — no LLM call, cheap enough to run inline. It's
called from `pipeline_orchestrator._run_committee_stage`, right after a round's decision is
persisted, wrapped in a bare `try/except Exception: logger.exception(...)` — the same non-fatal
contract `ContextEngine.build_context`/`RepositorySource.fetch_local_path` already use, so a bug
in this module can never break demand processing. It's also exposed as a manual "Analyze now"
button on the new dashboard page for re-checking without waiting for the next Committee round.

## Decision 3 — One suggestion per pattern, ever; never overwritten

`EvolutionRepository.get_by_pattern_key(project_id, specialist_key, change_type)` is the dedup
seam, backed by a DB unique constraint (`uq_evolution_suggestion_pattern`) as well as the
application check — at most one `EvolutionSuggestion` row exists per
`(project_id, specialist_key, change_type)`. It is created once, the first time the group crosses
`MIN_ROUNDS_FOR_SUGGESTION` (a module constant, `5` — no per-project tuning need has appeared, so
no new config surface was added) with every verdict in `{APROVADO, APROVADO_COM_RECOMENDACOES}`.
Once created, it is never regenerated or refreshed even as more matching rounds accumulate — the
description states the round count as a snapshot ("at least N rounds observed as of `<date>`"),
so a human's later accept/dismiss decision is never silently re-litigated by a subsequent
automatic re-run. `review_suggestion` only ever updates `status`/`reviewed_at` on that one row —
nothing in this codebase writes to `committee_convocation.yaml` or `routing.yaml` on its behalf;
applying a suggestion stays a manual step for a human, exactly as the roadmap specifies ("never an
automatic UPDATE").

## Consequences

- Additive only: one new table/migration (`df1aee6f7ad6`), one new port, one new service, one
  `try/except`-wrapped call site, one dashboard page. Every existing test passes unmodified.
- `SqlEvolutionRepository` is constructed directly inside `session_scope()` at each call site
  (`evolution_service.py`, `routes_dashboard.py`), same as every other `Sql*Repository` in this
  codebase today — not wired through `container.py`. `container.py` only wires the 5 true
  external-dependency ports (AIProvider/DocgenEngine/ContextEngine/RepositorySource/
  GraphMemoryPort); the SQL repositories being constructed ad-hoc pending `RepositoryProvider`
  (ADR-0006, Fases 2-8, still not started) is a known, already-documented gap — this module
  follows the existing convention rather than reopening that migration on its own.
- Verified structurally: `tests/unit/test_evolution_service.py` (threshold crossing, idempotency,
  below-threshold and blocking-verdict groups produce nothing, tenant-scoped review) and
  `tests/integration/test_dashboard.py::test_evolution_suggestions_page_renders_analyzes_and_reviews`
  (page render, on-demand analyze, accept action, 404 for unknown project). 73 passed, 3 skipped
  (same pre-existing Neo4j/API-key-gated pair — unrelated, no LLM call is involved anywhere in
  this module).
- `tests/integration/test_route_tenant_scoping.py`'s structural guardrail (ADR-0010) re-verified
  green covering the three new `/projects/{slug}/evolution...` routes without any change needed.

## Explicitly out of scope (per roadmap's own "Não fazer")

- **Any automatic edit of `committee_convocation.yaml`/`routing.yaml`.** Never implemented, never
  planned — the roadmap is explicit that this module only ever recommends.
- **A second pattern type** (e.g. a specialist that always blocks, or a playbook that's never
  actually cited in a verdict). Ship the one concrete case the roadmap names; extend only with
  real evidence of need, same discipline ADR-0008 already established for this codebase.
- **A configurable threshold.** `MIN_ROUNDS_FOR_SUGGESTION` stays a plain module constant.
- **Model fine-tuning or automatic prompt adjustment.** Never considered — explicitly excluded by
  the roadmap's own "Não fazer" list for this module.
- **Reusing `TechnicalDecision`.** Considered and rejected — see Decision 1.
