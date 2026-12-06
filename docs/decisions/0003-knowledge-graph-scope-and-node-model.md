---
titulo: "Knowledge Graph: node model and first-slice scope"
status: Accepted
date: 2026-07-30
---

# ADR-0003 — Knowledge Graph: Node Model and First-Slice Scope

**Scope:** PsyCortex (engineering — Módulo 08 of the official roadmap)
**Status:** Accepted
**Date:** 2026-07-30

## Context

Módulo 08 asks for "representação persistente do conhecimento do projeto... relacionar módulos,
classes, métodos, regras, banco, conceitos e documentação." Before this module, PsyCortex already
had one graph-shaped structure — the Mentor's learning-theme graph (`KnowledgeGraphEdge`,
`from_node`/`to_node` as raw strings, no separate node table, rendered by
`render_knowledge_graph_mermaid`). That graph answers "what has the team learned," a fundamentally
different question from "what does the target project look like" — the two must not share a
table or the roadmap's own risk note ("são dois grafos com propósitos diferentes — não misturar")
would be realized.

`docs/decisions/0002-context-engine-filesystem-scanner.md` already named this module as the
natural consumer of the Context Engine's repository scan (Módulo 07), and explicitly deferred
persistence to here.

## Decision

**Nodes reference IDs, not raw strings** — a deliberate departure from the Mentor graph's pattern.
`CodeGraphNode` (id, project_id, node_type, name, path) is its own table; `CodeGraphEdge`
references `from_node_id`/`to_node_id`. This is the one place PsyCortex's two graphs are allowed to
differ in shape, because this graph needs to be *queried by type* (e.g., "every FILE node") —
something a loose string-labeled graph can't support — while the Mentor's graph never needs that.

**First delivered slice has two edge sources, both reusing existing pipeline output where possible:**

1. **Semantic edges** — `ResearchedComponent`/`TechnicalDecision`, already extracted by
   `knowledge_service.py` every demand, become `CONCEPT --uses--> COMPONENT` and
   `CONCEPT --decided_for--> DECISION` edges. Zero new parsing.
2. **Structural edges** — a new best-effort scanner, **Python only**, resolving `import`/
   `from ... import` statements against the `.py` files actually present in the configured
   `repository_path`, producing `FILE --imports--> FILE` edges.

Both are idempotent via unique constraints (`project_id+node_type+name` on nodes,
`project_id+from_node_id+to_node_id+relation_type` on edges) — re-deriving the same fact from a
second demand, or a repeated scan, never creates a duplicate row. Verified by
`tests/unit/test_code_graph_repository.py` and the cross-demand check in
`tests/integration/test_knowledge_graph_pipeline_wiring.py`.

## Alternatives Considered

- **JS/TS (or other language) import resolution in this same slice.** Deferred, not rejected —
  the extractor's marker-file/extension pattern (mirroring Módulo 07's `_MARKER_FILES`/
  `_EXTENSION_LANGUAGE`) is already built to extend this way; Python was chosen first because
  PsyCortex's own codebase is Python (useful for dogfooding) and because relative-import
  resolution for JS/TS (`./foo`, extension-less requires, `index.js` fallback) is meaningfully
  more complex than Python's dotted-module resolution — not worth the added risk in the first
  slice.
- **AST parsing / full symbol resolution** (classes, methods, call graphs). Rejected for now, same
  reasoning as ADR-0002: no evidence yet that the simple import-statement version is
  insufficient, and it directly anticipates a level of analysis the Auditor (Módulo 09) may or may
  not actually need.
- **Hash/mtime-based incremental re-scanning**, to avoid re-scanning the whole repository on
  every demand. Rejected for now — the scan is already bounded by the same limits as the Context
  Engine (2000 files, 200KB/file) and runs once per demand as a local filesystem operation, not a
  network call; optimizing without a measured performance problem would be premature.
- **A dedicated graph-browsing page.** Deferred to Módulo 09/13 — this slice only adds a second
  Mermaid section to the existing per-demand detail page, the same pattern the Mentor's graph
  already uses, rather than building new UI surface ahead of a concrete need for it.

## Consequences

- Two structurally different graphs now coexist in the schema (`knowledge_graph_edges` for
  learning themes, `code_graph_nodes`/`code_graph_edges` for project structure) — intentional and
  documented here specifically so a future reader doesn't try to unify them.
- `infrastructure/context/scan_limits.py` was extracted from `FilesystemContextEngine` (Módulo 07)
  as a shared module, since the new structural extractor needs the exact same exclusion/size
  guards — a behavior-preserving refactor, re-verified against Módulo 07's existing test suite
  before the structural extractor was built on top of it.
- A component or file touched by many demands accumulates exactly one node, with multiple
  concept-to-component edges (one per demand) pointing at it — the graph's edge count grows with
  usage, its node count does not, for anything already known.

## Related Documents

- `psycortex/domain/entities.py` (`CodeGraphNode`, `CodeGraphEdge`)
- `psycortex/domain/ports.py` (`CodeGraphRepository`)
- `psycortex/application/knowledge_graph_service.py`
- `psycortex/infrastructure/context/structural_graph_extractor.py`
- `psycortex/infrastructure/context/scan_limits.py`
- `docs/decisions/0002-context-engine-filesystem-scanner.md`
