---
titulo: "Context Engine: lightweight filesystem scanner, not semantic indexing"
status: Accepted
date: 2026-07-29
---

# ADR-0002 — Context Engine: Lightweight Filesystem Scanner

**Scope:** PsyCortex (engineering — Módulo 07 of the official roadmap)
**Status:** Accepted
**Date:** 2026-07-29

## Context

Módulo 07 of the roadmap asks for a mechanism that understands "código, estrutura, documentação,
banco, dependências, histórico, convenções" and produces context for specialists. Before this
module, every specialist reasoned only about the demand's title/description text — no awareness
of the actual repository belonging to the team using the platform.

The roadmap explicitly separates this from Módulo 08 (Knowledge Graph, a persistent relational
representation of the project) and Módulo 09 (Auditor, which validates architecture/security/
quality). Both of those modules will need *some* way to see the codebase — the question this ADR
answers is how much "understanding" Módulo 07 itself should build, versus what it should leave for
those later modules.

## Decision

`FilesystemContextEngine` (`infrastructure/context/filesystem_context_engine.py`) is a stdlib-only
filesystem scanner, computed fresh on every pipeline run, with no persistence and no semantic/AST
parsing:

- Detects languages/frameworks via marker files (`package.json`, `requirements.txt`,
  `pyproject.toml`, `go.mod`, `pom.xml`, `*.csproj`, etc.) plus a file-extension histogram.
- Extracts a best-effort dependency list from those same marker files (JSON parsing for
  `package.json`, line/regex parsing for `requirements.txt`/`pyproject.toml`) — not a build-tool-
  grade parser; each extractor fails silently and independently.
- Reads a README excerpt and the last 10 `git log --oneline` entries when `.git`/`git` are
  available.
- Produces one `summary: str` string, capped at a total character budget, ready to inject
  directly into a specialist's prompt.

This is exposed through `domain/ports.py:ContextEngine` (a `Protocol`, following the same seam as
every other infrastructure boundary in the app) and wired into the `specialist_execution` stage
only — computed once per committee round, shared by every specialist in that round, never fed into
the committee or mentor stages in this first version.

## Alternatives Considered

- **Full AST/semantic indexing per language.** Rejected for now: large scope (a parser per
  supported language), no evidence yet that specialists need symbol-level understanding rather
  than a repository overview, and it directly anticipates Módulo 08's stated purpose (a real
  Knowledge Graph). Revisit if Módulo 08 or 09 need it and this module's output proves
  insufficient as their input.
- **Persist a `ProjectContext` snapshot and reuse it across runs (with a staleness/refresh
  policy).** Rejected: adds schema complexity and a cache-invalidation problem with no
  performance evidence that recomputing per-run is actually slow. Computing fresh every time is
  simpler and always accurate — the `ContextEngine.build_context()` contract doesn't change if
  caching is added later.
- **Feed context into the committee and mentor prompts too, not just specialist_execution.**
  Deferred, not rejected — natural next increment once the core wiring is validated in production
  use; keeping the first version's blast radius smaller made it easier to review and test.
- **Remote repository connectors (GitHub/GitLab APIs) instead of a local path.** Out of scope —
  that's Módulo 14 (Integrações). `Project.repository_path` is a local filesystem path for this
  MVP; the `ContextEngine` Protocol doesn't assume anything about how the path was obtained, so a
  connector-backed implementation can be added later without changing the contract.

## Consequences

- Zero new dependencies (stdlib `os`, `pathlib`, `json`, `re`, `subprocess` only).
- Security-relevant guardrails are load-bearing, not optional: excluded directories
  (`.git`, `node_modules`, `venv`, `__pycache__`, build/cache output, IDE folders) are pruned from
  traversal entirely (not filtered after the fact), file reads are capped at 200KB, and total
  files scanned are capped at 2000 — a target repository's size or contents can't turn a context
  build into a resource-exhaustion vector.
- `build_context()` never raises — an invalid/inaccessible `repository_path` degrades to an empty,
  explicit `ProjectContext`, matching the resilience pattern already used for the documentation
  and mentor stages (enrichment, not a hard requirement).
- `Project.repository_path` defaults to `null`/unset for every project, including `projects/default/`
  — no team's repository is assumed; each project opts in via its own `project.yaml`.

## Related Documents

- `psycortex/infrastructure/context/filesystem_context_engine.py`
- `psycortex/domain/ports.py` (`ContextEngine`, `ProjectContext`)
- `psycortex/application/pipeline_orchestrator.py` (`_run_specialist_execution_stage`)
- `tests/unit/test_context_engine.py`, `tests/integration/test_context_engine_pipeline_wiring.py`
