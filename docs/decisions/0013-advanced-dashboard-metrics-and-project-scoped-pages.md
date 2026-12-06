---
titulo: "Advanced Dashboard (Módulo 13): project-scoped metrics/knowledge-graph/learning pages, project-scoped metrics route"
status: Implemented
date: 2026-08-09
---

# ADR-0013 — Advanced Dashboard: Project-Scoped Metrics, Knowledge Graph, and Learning Pages

**Scope:** PsyCortex (Módulo 13; touches `domain/ports.py`, `infrastructure/db/repositories.py`, `application/metrics_service.py` (new), `interface/web/`)
**Status:** Implemented (2026-08-09)
**Date:** 2026-08-09

## Context

The dashboard (Módulo 05 level) only showed data scoped to one demand at a time
(`/projects/{slug}/demands/{id}`), plus two project-wide pages already delivered earlier this
session (`/projects/{slug}/decisions`, `/projects/{slug}/audits`). `docs/ROADMAP.md`'s Módulo 13
asked for the remaining project-wide views it had already named: a knowledge-graph page, an
aggregated learning-history page, and a metrics page — the first two of which already existed in
miniature, filtered to one demand, inside `demand_detail.html.j2` (its Mermaid block and "Learning
Generated" section). This module generalizes those to project scope and adds the metrics page.

## Decision 1 — `/metrics` becomes `/projects/{slug}/metrics`

The roadmap's own text names the done-criterion page as a bare `/metrics`, with no project scope.
Every dashboard page that reads project data has lived under `/projects/{slug}/...` since
ADR-0010 closed the cross-tenant leaks found there — a bare `/metrics` would either need to
aggregate across every project (a cross-tenant data leak to an unauthenticated page) or silently
default to one project (wrong, and fragile). This is the same kind of correction ADR-0009 made to
its own original `search_decisions` design and ADR-0011 made to the roadmap's literal
`_consolidate` reuse suggestion — the roadmap's *intent* (a metrics page) is honored; its literal
routing text is not, because it predates ADR-0010's tenant-scoping rule.

## Decision 2 — Metrics computed by direct N+1 query composition, no separate service/table

`application/metrics_service.py:compute_project_metrics` opens one `session_scope()` and composes
three existing repository methods (`SqlDemandRepository.list_for_project`, the new
`PipelineRepository.list_runs_for_project`, per-run `list_stages`/`list_committee_decisions`) —
matching the roadmap's own explicit recommendation ("calculada via query direta... sem necessidade
de um serviço de métricas separado"). The per-run stage/committee lookups are N+1 rather than one
aggregate SQL query; this mirrors the same multi-query composition style already used by
`demand_service.get_demand_trace` and `audit_service.get_audit_run_detail`, not a new pattern, and
is an accepted MVP-scale simplification, not an oversight — revisit only if a project's real run
count makes it measurably slow.

## Decision 3 — One new port method, justified by a confirmed need

`PipelineRepository.list_runs_for_project(project_id) -> list[PipelineRun]` is the only `Protocol`
extension this module makes. `PipelineRun` carries no `project_id` directly (only `demand_id`), so
`SqlPipelineRepository`'s implementation joins through `DemandModel` — the same join-to-reach-
`project_id` technique `SqlDecisionLedgerQueryRepository` (ADR-0009) already uses. Unlike
ADR-0007's rejected abstractions (ADR-0008), this method has an immediate, confirmed consumer
(`metrics_service.py`) in the same delivery, not a hypothetical future one.

## Decision 4 — Committee approval classification reuses `CommitteeVerdict.blocks_approval`

"First-round approval rate" classifies a round-1 `CommitteeDecision` as approved via
`not decision.consolidated_verdict.blocks_approval` — the property already defined in
`domain/enums.py` (`True` only for `NECESSITA_AJUSTES`/`REPROVADO`), not a new, possibly
inconsistent re-derivation of what counts as "approved" (`SEM_IMPACTO`, `APROVADO`, and
`APROVADO_COM_RECOMENDACOES` all count as non-blocking, i.e. approved for this metric).

## Consequences

- Additive only: one new Protocol method + implementation, one new application-layer file, three
  new dashboard routes/templates, no changes to any existing route or template's behavior.
- `knowledge_graph.html.j2`/`learning.html.j2` reuse `render_graph_mermaid`/
  `MentorRepository.list_learning_history` verbatim — the same functions `demand_detail.html.j2`
  already called, just invoked at project scope (no demand filter) instead of per-demand.
- `demand_list.html.j2` gained three more nav links alongside the existing decisions/audits links.

## Explicitly rejected alternatives

- **A bare, unscoped `/metrics` route** matching the roadmap's literal text. Rejected — see
  Decision 1.
- **A dedicated metrics table/materialized view, recomputed on a schedule.** Rejected as
  premature — no evidence of query cost being a real problem yet, and the roadmap explicitly
  warns against a separate metrics service at this stage.
