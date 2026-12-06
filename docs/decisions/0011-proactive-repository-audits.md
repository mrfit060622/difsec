---
titulo: "Proactive repository audits (Módulo 09, second half): AuditRun/AuditFinding orchestration, fixed roster as data, and closing a pre-existing forward-reference"
status: Implemented
date: 2026-08-09
---

# ADR-0011 — Proactive Repository Audits: AuditRun/AuditFinding Orchestration

**Scope:** PsyCortex (Módulo 09 — Auditor, proactive half; touches `application/`, `infrastructure/config_loader.py`, `interface/api/`, `interface/web/`)
**Status:** Implemented (2026-08-09)
**Date:** 2026-08-09

## Context

ADR-0009 built the *reactive* half of the Auditor (an immutable decision ledger over demands
that already ran through the pipeline). `docs/ROADMAP.md`'s Módulo 09 section always described a
second, *proactive* half: an on-demand scan of a project's whole repository, independent of any
demand, reusing existing specialists (Security Engineer, Code Reviewer, Database Engineer, Chief
Architect) to produce a list of findings — never an automatic code change.

**Starting point for this ADR, confirmed by reading the code (not assumed from memory or the
roadmap doc):** most of the domain/infrastructure foundation for this feature already existed,
under docstring references to "ADR-0011" that pointed at a file which didn't exist yet
(`docs/decisions/` only went up to `0010`). Already built, in a prior session that left no
matching memory or ADR: `AuditRun`/`AuditFinding` (`domain/entities.py`),
`AuditSeverity`/`AuditCategory` (`domain/enums.py`), `AuditRepository` Protocol +
`SqlAuditRepository` (full implementation), the `audit_runs`/`audit_findings` tables (migration
`81da2ce8bce3`, already applied), `SpecialistExecution.audit_run_id` (mutually exclusive with
`pipeline_stage_id`), `specialist_runner.execute_and_persist(..., audit_run_id=...)`,
`infrastructure/context/file_sampler.py` (bounded real file-content sampler), and
`infrastructure/llm/prompt_builder.build_audit_prompt` (system/user prompt + the
`_AUDIT_FINDINGS_SCHEMA` JSON schema). What was missing, and what this ADR actually delivers:
`application/audit_service.py` (the orchestrator), `interface/api/routes_audits.py`, a dashboard
list/detail page pair, and this document.

## Decision 1 — The audit roster is data, not code

`projects/default/committee_convocation.yaml` gains a top-level `audit_roster` key (a plain list
of specialist keys), read by a new `config_loader.load_audit_roster()`. This does **not** reuse
`committee_service.convene_roster`/`determine_change_types` — that mechanism keyword-matches
against a `Demand`'s title/description, which doesn't exist for a repository-wide scan.
Reapplying it here would mean bending a demand-shaped mechanism onto a shape it wasn't built for.
A flat, always-convened list is the correct, simpler mechanism for "these specialists always
review the whole repository" — and keeping it in `projects/<slug>/` data, not Python, matches the
project's standing rule that adding/tuning what a specialist does is a content change, never a
code change.

## Decision 2 — Findings are ordered by the same *pattern* as committee consolidation, not the same function

`docs/ROADMAP.md`'s original sketch said the Auditor should "reuse `committee_service._consolidate`
(or a variant)" to group findings by severity. Read literally, that doesn't transfer:
`_consolidate` merges several `IndividualVerdict`s into **one** `CommitteeVerdict` for a single
committee round — an audit produces a list of **independent** findings that only needs sorting,
never merging into one outcome. `audit_service.py` reuses the *idea* — a worst-first ordering
list, `_SEVERITY_SORT_ORDER = [CRITICAL, HIGH, MEDIUM, LOW]`, mirroring
`committee_service._SEVERITY_ORDER`'s shape — applied as a sort key over `AuditFinding.severity`,
not a call into `_consolidate` itself. This is the same kind of documented, deliberate deviation
from an original sketch that ADR-0009 made for `search_decisions` (Graphiti-backed in the
original proposal, plain SQL in what shipped) — correcting a plan against what the real code
actually supports, not silently diverging from it.

## Decision 3 — An unconfigured repository is a failed run, never a silent empty success

If `Project.repository_path` is unset, `run_audit` finishes the run as `FAILED` with an explicit
error and never calls a specialist. The alternative — quietly completing with zero findings —
would be indistinguishable from "we audited this repository and found nothing," which is false
and, given the project's compliance-audit direction, the wrong failure mode to allow.

## Decision 4 — One commit per specialist inside a run

`run_audit` commits after each specialist's `execute_and_persist` call (and after that
specialist's findings are persisted), extending ADR-0001's per-stage-commit rule to this new run
type: one specialist's failure never discards findings already produced by specialists that ran
before it in the same audit.

## Decision 5 — Specialists act as advisors, never implementers

`execute_and_persist` is called with `SpecialistRole.ADVISOR` for every audit call — an audit
finding is a recommendation, structurally the same role a specialist plays as a committee member,
never `IMPLEMENTER`.

## A note on `AuditRepository.finish_run`

`SqlAuditRepository.finish_run` (pre-existing) always stamps `finished_at`, so it cannot be used
to mark an interim `RUNNING` state without that timestamp lying while work is still in progress.
`run_audit` does not attempt an interim status transition — a run stays `PENDING` (its value at
`create_run`) until `finish_run` is called once, with a real terminal outcome
(`COMPLETED`/`FAILED`). This trades away a "currently running" distinction in the dashboard for
correctness of the stored timestamp; adding a dedicated `mark_running` port method is a candidate
fast-follow if that distinction turns out to matter in practice, not built speculatively here.

## Consequences

- Additive only: no existing Protocol, entity, or migration changed — every piece this ADR
  builds on (`AuditRepository`, `AuditRun`/`AuditFinding`, the migration, `execute_and_persist`'s
  `audit_run_id` parameter, `file_sampler`, `build_audit_prompt`) was already in place.
- New surfaces: `POST/GET /api/projects/{slug}/audits`, `GET /api/projects/{slug}/audits/{run_id}`;
  dashboard pages `/projects/{slug}/audits` and `/projects/{slug}/audits/{run_id}`, linked from
  the project's demand list.
- Closes a real structural-test regression found while wiring these routes, unrelated in origin
  to this feature but directly relevant to it: `tests/integration/test_route_tenant_scoping.py`
  (ADR-0010's structural guardrail against cross-tenant route leaks) had been silently passing
  vacuously — a newer Starlette wraps each `include_router()` call's routes in an
  `_IncludedRouter` object with no `.path` of its own, so iterating `app.routes` directly stopped
  seeing any real endpoint, including every route added by every module since. Fixed by
  recursing into `_IncludedRouter.original_router.routes`; re-verified the test now actually
  inspects all real routes (including the new audit ones) before relying on it as this feature's
  safety net.

## Explicitly rejected alternatives

- **A dedicated "Auditor" specialist.** Rejected, per the roadmap's own original reasoning: the
  needed expertise already exists across Security Engineer/Code Reviewer/Database
  Engineer/Chief Architect; a monolithic specialist would duplicate their playbooks/skills rather
  than reuse them.
- **Reusing `convene_roster`/`determine_change_types` for audit roster selection.** Rejected —
  see Decision 1; that mechanism is demand-text-shaped and an audit has no demand text.
- **Automatic scheduling of recurring audits.** Out of scope — the roadmap explicitly named this
  a future possibility ("ou um agendamento futuro"), not a requirement of this delivery; only the
  manually-triggered `POST` path is built.
- **An automatic code fix/action from a finding.** Rejected outright, not just deferred — the
  module's stated objective is "validar... sem alterar código, apenas recomendar." Nothing in
  this design gives `AuditFinding` any write path back into the repository.
