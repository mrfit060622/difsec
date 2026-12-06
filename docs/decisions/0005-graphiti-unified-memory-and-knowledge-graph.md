---
titulo: "Graphiti as the unified memory/knowledge graph layer — supersedes the Módulo 08 node model"
status: Accepted
date: 2026-08-03
---

# ADR-0005 — Graphiti as the Unified Memory/Knowledge Graph Layer

**Scope:** PsyCortex (engineering — Módulo 08, plus the Mentor's graph from Módulo 06/11)
**Status:** Accepted
**Date:** 2026-08-03

## Context

ADR-0003 deliberately kept two structurally different graphs: the Módulo 08 code/knowledge graph
(`CodeGraphNode`/`CodeGraphEdge`, ID-referencing, SQL, idempotent via unique constraints) and the
Mentor's learning-theme graph (`KnowledgeGraphEdge`, raw strings, no dedup). The user asked to
adopt Graphiti (getzep/graphiti — a temporal knowledge graph library, Neo4j-backed, LLM-driven
entity/fact extraction) as the platform's memory layer, and to build it as the definitive
architecture rather than a temporary SQLite implementation migrated later. This closes that gap by
retiring both SQL-based graphs in favor of one Graphiti-backed store per project.

Three infrastructure decisions were made with the user before implementation, since each has a
real cost:

- **Graph backend: Neo4j**, not FalkorDB — the better-supported backend for Graphiti today,
  official Docker image, added as a new `docker-compose.yml` service. The MVP is no longer
  "SQLite only, zero external services" — this is an accepted, explicit trade for a real temporal
  knowledge graph instead of a hand-rolled one.
- **Embeddings: OpenAI** (`text-embedding-3-small`) — Anthropic has no embeddings API, so Graphiti
  needs a second AI provider for embeddings/semantic search only, configured via a new
  `OPENAI_API_KEY` setting. Anthropic (`graphiti-core[anthropic]`) remains the extraction LLM, kept
  consistent with the platform's Anthropic-first stance for all generated text.
- **Existing fixture data discarded** — `code_graph_nodes`, `code_graph_edges`, and
  `knowledge_graph_edges` held only development/fixture rows; the migration drops them outright,
  no export step.

## Decision

**One port, `GraphMemoryPort` (`domain/ports.py`), replaces `CodeGraphRepository` and the graph
half of `MentorRepository`.** `LearningHistoryEntry`/`MentorRepository.add_learning_entry` /
`list_learning_history` are untouched — that's a tabular audit log, not graph data, and stays in
SQL.

**The interaction model changes from deterministic CRUD to episode ingestion + fact retrieval.**
The old `get_or_create_node`/`get_or_create_edge` API assumed the caller already knew the exact
entity identity to upsert. Graphiti's model is different: callers hand over an episode (a body of
text describing what happened) and Graphiti's own LLM-driven extraction resolves entities/facts
from it, including deduplication against what it already knows — there is no
application-level "get-or-create by exact name" anymore. `GraphMemoryPort` reflects this:

```
add_episode(project_id, name, body, source_description, reference_time) -> EpisodeResult
search_facts(project_id, query, limit) -> list[GraphFact]
get_recent_facts(project_id, limit) -> list[GraphFact]
```

`GraphFact` (source_name, target_name, relation, valid_at, invalid_at) replaces both
`CodeGraphNode`/`CodeGraphEdge` and `KnowledgeGraphEdge` as the one shape the dashboard renders and
the Mentor reads back — `docgen/engine.py` now has a single `render_graph_mermaid()`, and
`demand_detail.html.j2` has one "Knowledge Graph" section instead of two.

**Writers are unchanged in what they extract data from, only in where it goes.** Módulo 08's two
sources of fact are preserved exactly as ADR-0003 designed them:

1. Semantic — `ResearchedComponent`/`TechnicalDecision` (already flowing through
   `knowledge_service.py`) become one episode's worth of text per demand.
2. Structural — `structural_graph_extractor.py`'s deterministic, Python-only regex import scanner
   is **unchanged** (still no AST, still the same scan limits from Módulo 07) — only its output
   now becomes episode text instead of `get_or_create_edge` calls. The rationale in ADR-0003 for
   why this stays regex-based, not AST-based, still applies; only the storage backend changed.

The Mentor stage (`mentor_service.run_mentor_stage`) now reads prior context via
`graph_memory.get_recent_facts()` (replacing `mentor_repo.list_graph_edges()`) and writes new
edges as an episode via `graph_memory.add_episode()` (replacing `mentor_repo.add_graph_edges()`).

**`GraphitiMemoryAdapter` (`infrastructure/graph/graphiti_adapter.py`) is the only concrete
implementation**, wrapping a single long-lived `graphiti_core.Graphiti` client. Two implementation
details worth calling out explicitly:

- Graphiti's client is async-first; the rest of PsyCortex is 100% synchronous (confirmed: zero
  `async def` anywhere in `psycortex/` before this change). Each adapter method bridges with
  `asyncio.run()`. This is safe today because FastAPI routes in this codebase are `def`, not
  `async def` (already run on Starlette's threadpool), and the pipeline never calls the adapter
  concurrently from its own async context. **If the pipeline gains real concurrency or the
  interface layer moves to `async def` routes, this bridge must be revisited** — it is an accepted
  MVP trade-off, not a long-term design.
- Graphiti's constructor requires a cross-encoder reranker client even though the search recipe
  used here (`COMBINED_HYBRID_SEARCH_RRF`) never invokes it. Rather than let Graphiti fall back to
  reading `OPENAI_API_KEY` from the process environment directly (bypassing `config.py`'s "no
  other module reads os.environ" seam), the adapter constructs `OpenAIRerankerClient` explicitly
  with the same OpenAI key already needed for embeddings — no new config surface added.

## Alternatives Considered

- **Kuzu (embedded, no server) instead of Neo4j.** Considered first, since it would have kept the
  "zero external services" property of the SQLite-only MVP. Rejected by the user in favor of
  building the real target architecture (Neo4j) once, instead of an embedded implementation that
  would need migrating later.
- **Keep the two graphs separate, just re-point each at Graphiti with two different group_id
  namespaces or two different Graphiti instances.** Rejected — the user explicitly asked for a
  single unified memory/graph layer; maintaining two parallel Graphiti wirings would preserve the
  exact duplication ADR-0003 already flagged as a known tension, without gaining anything from the
  migration.
- **Dual-write (old SQL tables + Graphiti) during a transition period.** Rejected — the user asked
  for the definitive architecture from the start, not an incremental migration; fixture-only data
  made a clean cut safe.
- **A dedicated `EmbedderPort`/`RerankerPort` in `domain/ports.py`**, so any future feature needing
  embeddings could reuse it outside the Graphiti adapter. Rejected for now — nothing else in
  PsyCortex needs embeddings today; introducing a port with a single caller is premature
  abstraction, and it can be extracted later if a second consumer appears.

## Consequences

- The MVP now depends on two external services beyond the LLM API: Neo4j (new `docker-compose.yml`)
  and OpenAI (embeddings only). `README.md` setup grew a `docker compose up -d neo4j` +
  `python scripts/init_graphiti.py` step; `psycortex/main.py`'s FastAPI `lifespan` also calls
  `build_indices_and_constraints()` on every startup (idempotent) so a fresh `docker compose up`
  self-configures without a manual step.
- Entity/fact deduplication is no longer something PsyCortex's own code guarantees or can unit-test
  deterministically — it's delegated to Graphiti's LLM-driven resolution. `tests/unit/
  test_code_graph_repository.py` (which asserted exact get-or-create idempotency) is gone with no
  replacement of that kind; the new `tests/integration/test_graphiti_knowledge_pipeline.py` only
  asserts the integration's shape (episodes round-trip, two related episodes don't error), gated
  behind real Neo4j + Anthropic + OpenAI credentials via the `graphiti_memory` fixture in
  `tests/conftest.py`, and skips automatically otherwise.
- All other pipeline-level tests (orchestrator, per-stage-commit, context engine wiring, e2e, API,
  dashboard) now depend on `tests/fakes.py:FakeGraphMemory`, an in-memory `GraphMemoryPort` double
  — this keeps the existing "no real API key needed" test philosophy for everything except the one
  new Graphiti-specific integration test.
- The dashboard's two Mermaid sections became one; `Project.repository_path`'s Módulo 09 (Auditor)
  design already anticipated consulting "the Knowledge Graph" — that now concretely means
  `GraphMemoryPort.search_facts`, a small head start on that module, not implemented here.

## Related Documents

- `psycortex/domain/ports.py` (`GraphMemoryPort`, `GraphFact`, `EpisodeResult`)
- `psycortex/infrastructure/graph/graphiti_adapter.py`
- `psycortex/application/knowledge_graph_service.py`
- `psycortex/application/mentor_service.py`
- `docker-compose.yml`, `scripts/init_graphiti.py`
- `psycortex/infrastructure/db/migrations/versions/fc04291821e4_drop_legacy_code_graph_and_mentor_graph_.py`
- `docs/decisions/0003-knowledge-graph-scope-and-node-model.md` (superseded for storage/node model;
  the structural extractor's own design rationale still stands)
