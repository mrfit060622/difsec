---
titulo: "Unit of Work: completing the composition root and fixing the config_loader inversion"
status: Implemented
date: 2026-08-04
---

# ADR-0006 — Unit of Work: Completing the Composition Root and Fixing the config_loader Inversion

**Scope:** PsyCortex (engineering — cross-cutting, persistence and composition root)
**Status:** Implemented
**Date:** 2026-08-04 (Fases 2-8 completed 2026-08-23)

## Implementation Status

- **Fase 1 — done (2026-08-04):** the `config_loader` inversion fix. `ProjectRuntimeConfig` moved
  from `application/pipeline_orchestrator.py` to a new `domain/config.py` (plain dataclass, no
  behavior change). `infrastructure/config_loader.py` now imports it from `domain/config`, never
  from `application/` — the one genuine backwards-dependency this ADR identified is closed.
  `pipeline_orchestrator.py` also dropped its now-unused `dataclasses.field` import as a result
  (dead code found while moving the class — nothing else in the file used it). All import sites
  updated in the same pass: `infrastructure/config_loader.py` and the four test files that
  constructed `ProjectRuntimeConfig` directly (`tests/integration/test_pipeline_orchestrator.py`,
  `test_per_stage_commit_visibility.py`, `test_knowledge_and_mentor.py`,
  `test_context_engine_pipeline_wiring.py`). Full suite green before and after (26 passed, 2
  skipped — the 2 skips are the Neo4j-gated Graphiti test, unrelated to this change).
- **Fase 2 — done (2026-08-23):** the `PipelineDependencies.docgen_engine` typing leak fixed —
  retyped from the concrete `DocgenEngine` to the `DocgenPort` Protocol in
  `pipeline_orchestrator.py`, and `container.get_docgen_engine()`'s return type fixed the same way
  (still constructs `DocgenEngine`, just no longer advertises the concrete type). No behavior
  change.
- **Fases 3-8 — done (2026-08-23).** `RepositoryProvider` added as a `Protocol` in
  `domain/ports.py`, extended beyond this ADR's original 6 properties to all 10 repository ports
  that exist today (Módulos 09/13/15 added `AuditRepository`, `EvolutionRepository`,
  `PlaybookSnapshotRepository`, `DecisionLedgerQueryPort` after this ADR was written).
  `infrastructure/db/repository_provider.py:SqlRepositoryProvider` is the only implementation,
  replicating `session_scope()`'s exact commit/rollback/close semantics.
  `container.get_repository_provider()` wires it — deliberately not `@lru_cache`'d, the one
  function in `container.py` that isn't, since a provider is one-per-unit-of-work. All 8 call sites
  that constructed `Sql*Repository` directly (not just this ADR's original 4) migrated:
  `application/demand_service.py`, `audit_service.py`, `evolution_service.py`,
  `metrics_service.py`, and `interface/api/routes_demands.py`, `routes_projects.py`,
  `routes_audits.py`, `interface/web/routes_dashboard.py`. Mechanical, one file at a time, full
  suite green after each (152 passed, 3 skipped throughout, plus a new
  `tests/unit/test_repository_provider.py`). `scripts/seed_project.py` deliberately left
  unmigrated — operator tooling at the same composition-root level as `container.py`/`main.py`
  themselves, not `application`/`interface` code this ADR's layering rule governs.
  `grep -rn "session_scope()\|Sql\w*Repository(" psycortex/application psycortex/interface`
  returns nothing, confirming no call site was missed. Verified against the real FastAPI app (not
  just pytest) via `TestClient` hitting `/`, `/projects/{slug}/metrics`, `POST /api/demands`,
  `/projects/{slug}/audits`, etc. against a real SQLite DB — all 200.

## Context

A full architectural audit on 2026-08-04 found that PsyCortex's own stated rule —
`domain → application → infrastructure → interface`, every external dependency behind a
`Protocol` in `domain/ports.py`, `container.py` as the single composition root — is only enforced
for 4 of the 10 `Protocol`s currently declared: `AIProvider`, `ContextEngine`, `GraphMemoryPort`,
and `DocgenPort` (the latter also inconsistently, since `container.get_docgen_engine()` returns
the concrete `DocgenEngine` type rather than `DocgenPort`).

The other 6 — all persistence ports (`ProjectRepository`, `DemandRepository`,
`PipelineRepository`, `KnowledgeRepository`, `MentorRepository`, `DocumentRepository`) — are never
wired in `container.py`. Instead, every call site that needs one opens its own
`session_scope()` and constructs the concrete `Sql*Repository` class directly. This pattern is
duplicated identically in four places: `application/demand_service.py` (all 6), and three
`interface/` route files (`routes_demands.py`, `routes_projects.py`, `routes_dashboard.py`, one or
two repositories each). `routes_projects.py` is the most extreme case: the route has zero
`application/` indirection between the HTTP handler and the SQL repository.

Separately, the same audit found a genuine **backwards** dependency (not just a missing
indirection): `infrastructure/config_loader.py` imports `ProjectRuntimeConfig` from
`application/pipeline_orchestrator.py`. This is the one violation in the audit that breaks the
unidirectional layering rule itself, not merely the "go through a `Protocol`" convention — an
`infrastructure/` module has no business depending on `application/`.

Both problems share a root cause worth naming honestly: `Session`-scoped repositories cannot be
`@lru_cache` singletons the way `AIProvider`/`ContextEngine`/`GraphMemoryPort` can, because they
carry per-unit-of-work state. The codebase never designed a second, equally-formal wiring path for
that case — it just let call sites construct repositories inline, which is what atrophied into the
6-orphaned-ports gap above.

## Decision

**Introduce `RepositoryProvider` as a `Protocol` in `domain/ports.py`** — a Unit-of-Work
abstraction that is the single seam `application/` and `interface/` use to reach persistence,
replacing direct construction of `Sql*Repository` classes at every call site:

```python
class RepositoryProvider(Protocol):
    def __enter__(self) -> "RepositoryProvider": ...
    def __exit__(self, *exc_info) -> None: ...

    @property
    def projects(self) -> ProjectRepository: ...
    @property
    def demands(self) -> DemandRepository: ...
    @property
    def pipelines(self) -> PipelineRepository: ...
    @property
    def knowledge(self) -> KnowledgeRepository: ...
    @property
    def mentor(self) -> MentorRepository: ...
    @property
    def documents(self) -> DocumentRepository: ...

    def commit(self) -> None: ...
    def rollback(self) -> None: ...
```

`infrastructure/db/repository_provider.py:SqlRepositoryProvider` is the only implementation —
it wraps the existing `session_scope()`/`Sql*Repository` construction exactly as it happens today,
just relocated behind one class instead of duplicated at four call sites.
`container.py` gains `get_repository_provider() -> RepositoryProvider`. This closes the
6-orphaned-ports gap: `container.py` goes from wiring 4/10 declared `Protocol`s to 10/10 (11
counting the additions in ADR-0007).

**Move `ProjectRuntimeConfig` to a new `domain/config.py`.** It is a plain configuration
dataclass with no framework dependency and no reason to live in
`application/pipeline_orchestrator.py` structurally — its only role there was convenience.
`infrastructure/config_loader.py` then imports from `domain/`, never from `application/`, and the
unidirectional layering rule holds without exception anywhere in the codebase.

**Also fix, in the same pass:** `PipelineDependencies.docgen_engine` (in
`pipeline_orchestrator.py`) is typed as the concrete `DocgenEngine` class instead of the
`DocgenPort` `Protocol` that already exists — inconsistent with `graph_memory: GraphMemoryPort` in
the same dataclass. Retype it to `DocgenPort`; no behavior changes.

## Alternatives Considered

- **Leave the two-tier DI model as-is, just document it honestly** (rewrite the docstrings in
  `container.py`/`ports.py` to describe singleton-vs-per-session wiring as two intentional,
  different mechanisms, instead of claiming one uniform seam). Rejected as the primary fix — it's
  cheaper, but it doesn't resolve the actual rigidity: swapping SQLite for PostgreSQL, or testing a
  use-case against a pure fake repository set, still requires touching four scattered files. Worth
  doing as a secondary docstring cleanup once `RepositoryProvider` lands, but not a substitute for
  it.
- **A repository-per-port factory function instead of one `RepositoryProvider` object**
  (`get_project_repository(session)`, `get_demand_repository(session)`, etc., six separate
  functions). Rejected — it still leaves every call site responsible for opening its own
  `session_scope()` and threading the same `session` through six factory calls; `RepositoryProvider`
  collapses that into one `with` block per unit of work, which is the actual duplication being
  removed (see the audit's finding #11: the `with session_scope() as session: repo =
  SqlXRepository(session)` idiom repeated four times).
- **Dependency-injection framework** (e.g. `dependency-injector`, FastAPI's own `Depends()` used
  project-wide instead of a hand-rolled `container.py`). Rejected — `container.py` already works
  and is small; introducing a framework to solve a problem that a dataclass-shaped `Protocol`
  solves just as well would be a new external dependency for no proportional gain.

## Consequences

- Every one of the four call sites that constructs `Sql*Repository` directly today
  (`demand_service.py`'s five functions, `routes_demands.py`, `routes_projects.py`,
  `routes_dashboard.py`) migrates to `with container.get_repository_provider() as repos: ...`
  — mechanical, one file at a time, no behavior change per the migration plan (each step keeps the
  full test suite green).
- `container.py` becomes honestly the single composition root — no exceptions, no docstring
  overstating what's enforced.
- The PostgreSQL-readiness already implied by `config.py`'s `database_url` setting becomes real in
  practice: swapping backends touches `SqlRepositoryProvider` and nothing else.
- `infrastructure/config_loader.py` depends only on `domain/`, closing the one genuine
  layering-direction violation found in the 2026-08-04 audit.

## Related Documents

- Full audit: architectural review, 2026-08-04 (session record, not a standalone doc).
- `docs/decisions/0005-graphiti-unified-memory-and-knowledge-graph.md` — the last port added to
  `domain/ports.py` before this one; `RepositoryProvider` follows the same "one `Protocol`, one
  concrete adapter" shape.
- `docs/decisions/0007-agent-execution-abstraction-and-multi-provider-ai.md` — the companion ADR
  proposed in the same session, extending `container.py`'s wiring further for agent execution and
  multi-provider AI.
