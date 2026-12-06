---
titulo: "Pause/approve/reject for committee verdicts with recommendations"
status: Implemented
date: 2026-09-19
---

# ADR-0026 — Pause/Aprovar/Reprovar for Committee Verdicts with Recommendations

**Scope:** PsyCortex/DifSec (`domain/enums.py`, `domain/entities.py`, `infrastructure/db/models.py`,
one Alembic migration, `infrastructure/db/repositories.py`, `domain/ports.py`,
`application/pipeline_orchestrator.py`, `application/demand_service.py`,
`application/deployment_service.py`, `interface/api/routes_demands.py`, frontend trace view)
**Status:** Implemented (2026-09-19)
**Date:** 2026-09-19

## Context

Before this change, `run_demand_pipeline` auto-looped the Committee up to `committee_round_cap`
(2) rounds whenever a verdict blocked approval (`necessita_ajustes`/`reprovado`), re-running the
specialists with the previous round's feedback each time, and only stopped for a human at the cap.
A verdict of `aprovado_com_recomendacoes` — recommendations that don't block approval — never
paused at all; the demand completed automatically and the recommendations were only ever visible
inside the generated committee opinion document, easy to miss.

User-reported requirement: every recommendation a specialist or the Committee surfaces should be
actionable, and a human should get a real chance to act on it (go apply the fix in the actual
codebase) before the demand closes — not have the platform silently keep spending LLM calls
re-reviewing itself. Concretely: a **pausar** option to step away and apply the recommendation,
with the analysis still there (no re-analysis) when they come back, plus **aprovar** and
**reprovar** to close the demand either way.

## Decision 1 — Stop at the first round with recommendations, not just at the round cap

`CommitteeVerdict.has_recommendations` (`aprovado_com_recomendacoes`, `necessita_ajustes`,
`reprovado`) replaces `blocks_approval` as `run_demand_pipeline`'s stop condition. The multi-round
auto-retry loop is removed entirely — every verdict with a recommendation now routes to
`DemandStatus.NEEDS_HUMAN_REVIEW` after round 1, instead of the pipeline silently re-running
specialists with committee feedback for up to `committee_round_cap` rounds. `committee_round_cap`
itself is left in place (still read by settings/config) since nothing currently re-enters a second
round, but it no longer drives any control flow in the orchestrator.

Rejected alternative: keep the existing auto-loop and only add pause/aprovar/reprovar at the round
cap. Explicitly not what was asked — the auto-loop is exactly the "AI keeps re-reviewing itself
instead of a human deciding" behavior the request was about, and it applied to `necessita_ajustes`/
`reprovado` only, never surfacing `aprovado_com_recomendacoes` at all.

## Decision 2 — Pause is a pure status flip, reject only skips the un-actionable stages

`pause_demand`/`resume_demand`/`reopen_demand` never touch a pipeline stage — they only flip
`Demand.status`/`PipelineRun.status` (via the new `set_run_status`, which unlike `finish_run`
doesn't stamp `finished_at` unless told to) and, for pause/reject, timestamp the relevant
`CommitteeDecision` row. No re-analysis, no new AI call, matching "retomar já com o contexto, sem
reanalisar" — because there's nothing to reanalyze, nothing was ever discarded.

`reject_after_human_review` mirrors `resume_after_human_approval` but only runs
`_run_documentation_stage` (the committee opinion document, for the audit trail of why the demand
closed this way) — never `knowledge_registration` or `mentor`, since there is no accepted delivery
to extract knowledge from or teach from. Because it makes no LLM call, `reject_demand` runs
synchronously in the request instead of as a `BackgroundTasks` job the way approve does.

## Decision 3 — Reopen is available from either closed state, always lands on `NEEDS_HUMAN_REVIEW`

A `COMPLETED` or `REJECTED` demand can be reopened back to `NEEDS_HUMAN_REVIEW` as long as it has
at least one recorded `CommitteeDecision` — regardless of whether it was ever paused/approved/
rejected by a human before (an auto-completed demand with a clean verdict can still be reopened).
`completed_at`/`finished_at` are cleared on reopen (`clear_completed_at`/`clear_finished_at`) so
execution-time displays don't misreport a still-open run as already finished.

## Decision 4 — `can_deploy` gates on demand status too, not just the verdict

Closing a gap this change would otherwise open: `_APPROVED_VERDICTS` includes
`aprovado_com_recomendacoes`, which now always routes through a human decision — a human can
`reprovar` a demand whose last verdict was still `aprovado_com_recomendacoes`. `can_deploy`
(`deployment_service.py`) now also checks `Demand.status != REJECTED` before checking the verdict,
so a reprovado demand is never deployable regardless of what its last verdict said.

## Consequences

- Additive to the schema: five nullable columns on `decisoes_comite`
  (`pausado_por`/`pausado_em`/`reprovado_por`/`justificativa_reprovacao`/`reprovado_em`), two new
  `DemandStatus` members (`paused`, `rejected`), no changes to any existing column or enum member.
- Behavior change (not purely additive): a demand whose Committee verdict is
  `aprovado_com_recomendacoes` no longer auto-completes — it now stops at `NEEDS_HUMAN_REVIEW`
  like a blocking verdict always did. This is the intended effect of Decision 1, not a side effect.
- Four new endpoints under `/api/projects/{slug}/demands/{id}/`: `reject`, `pause`, `resume`,
  `reopen` — `approve` (ADR-0023) is unchanged.

## Explicitly rejected / deferred

- **Keeping the multi-round auto-retry loop alongside the new human decision point.** Rejected —
  see Decision 1. Running another (paid) committee round in the background while a human is
  mid-decision on the current one is wasteful and creates a race between the two.
- **A fourth "run another AI round" action alongside pausar/aprovar/reprovar.** Not requested;
  `reopen_demand`'s contract (no new AI call) would need to special-case it. Left for a future
  change if a real need for it shows up.
