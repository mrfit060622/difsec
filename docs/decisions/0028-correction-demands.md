---
titulo: "Demandas de correção: nova demanda vinculada à original, em vez de reabrir com código novo"
status: Implemented
date: 2026-09-19
---

# ADR-0028 — Correction Demands: a New Demand Linked to the Original

**Scope:** PsyCortex/DifSec (`domain/entities.py`, `infrastructure/db/models.py`, one Alembic migration,
`infrastructure/db/repositories.py`, `infrastructure/vcs/git_diff_reader.py`,
`application/correction_service.py`, `application/code_review_service.py`,
`application/demand_service.py`, `interface/api/routes_demands.py`, frontend demand detail page)
**Status:** Implemented (2026-09-19)
**Date:** 2026-09-19

## Context

A review can end with findings (`necessita_ajustes`, `reprovado`, or recommendations), the code is then
fixed outside the platform, and the fix needs to be analyzed. Two options were considered: reopen the
original demand and feed it the corrected code, or create a new demand and reuse the history.

`reopen_demand` (ADR-0026) does not analyze anything: it returns a closed demand to
`NEEDS_HUMAN_REVIEW` reusing the last committee analysis, with no AI call. A demand also has exactly one
pipeline run (`get_run_by_demand`), its verdict and human decision (ADR-0023/0026) describe the code that
was actually analyzed, and `can_deploy` gates on that status/verdict.

## Decision 1 — A new demand, linked to the original

`POST /projects/{slug}/demands/{id}/corrections` creates a new demand and runs the normal pipeline on it.
The original is never modified: its verdict, human approval/rejection and audit trail keep describing the
code they were about. Two nullable columns on `demandas`: `demanda_origem_id` (self FK) and
`commit_analisado`. Available while the origin is `needs_human_review`, `paused`, `rejected` or
`completed` and has a committee decision (`CORRECTABLE_STATUSES`).

Rejected alternative: reopen the same demand with the corrected code. It would need multiple runs per
demand, would rewrite what "aprovado" referred to, would have to un-reject a rejected demand (deploy
gate), and would recreate the multi-round auto-loop ADR-0026 removed.

## Decision 2 — History reused deterministically, from the database

The correction's description starts with a section built from the origin's last `CommitteeDecision`
(`build_origin_context`): verdict, summary, risks, rejected items, pending items, recommendations and any
human decision, with per-list and per-item caps so the prompt (and keyword routing over the description)
stays small. It asks the Committee to verify item by item whether each finding was addressed and whether
the fix introduced new problems. Built from the persisted decision, not from Graphiti's project-wide
`get_recent_facts`, so it is always about exactly this origin demand.

## Decision 3 — The diff under review is the fix, not the whole change

A git review records the SHA `head_ref` resolved to (`commit_analisado`). A correction's default base is
that SHA, so the reviewed diff is `commit_analisado...head_ref`, i.e. what changed since the version that
was analyzed; `base_ref` can override it (e.g. `main`, to review the whole change again). Chains work:
each correction records its own head SHA. Pasted-diff demands take `before_code`/`after_code` again
instead (there is no repository to diff). Exactly one of the two modes per request.

## Consequences

- Additive schema: two nullable columns. **Production databases need `alembic upgrade head`.**
  Verified on SQLite (upgrade and downgrade over the full chain); not run against SQL Server.
- The trace exposes `origin_demand` and `correction_demands` (`{id, title, status}` only — the full
  `description` carries the whole diff); the detail page links both ways and offers the form.
- Only the fix's delta is shown to the Committee by default. Interactions between the fix and unchanged
  code are visible only through `base_ref` overrides or the origin's findings text.
- Demands created before this change have no `commit_analisado`: their git-mode corrections must pass
  `base_ref` (the API answers 400 saying so).
- A force-pushed branch may no longer contain the recorded SHA locally; the diff reader then reports the
  reference as missing and the caller passes `base_ref` explicitly.
- `tests/conftest.py` now forces `AI_PROVIDER=anthropic` and resets the rate limiter's counters between
  tests: the suite as a whole exceeded the 120 requests/minute per-IP ceiling and later tests got 429s.

## Explicitly rejected / deferred

- **Editing the origin's code or verdict in place.** See Decision 1.
- **A fourth "run another AI round" action on the same demand.** Still not built (ADR-0026).
- **Injecting the origin's findings through the knowledge graph.** Non-deterministic and project-wide;
  see Decision 2.
