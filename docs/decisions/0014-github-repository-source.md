---
titulo: "Integrações (Módulo 14): GitHub as the first repository source, RepositorySource port"
status: Implemented
date: 2026-08-09
---

# ADR-0014 — GitHub as the First Repository Source

**Scope:** PsyCortex (Módulo 14, GitHub only; touches `domain/`, `infrastructure/vcs/` (new), `infrastructure/db/`, `application/demand_service.py`, `application/audit_service.py`, `infrastructure/config_loader.py`)
**Status:** Implemented (2026-08-09) — GitHub only; GitLab/Azure DevOps/database connectors/IDE integrations explicitly out of scope for this delivery
**Date:** 2026-08-09

## Context

`Project.repository_path` has always assumed a local filesystem path — what the Context Engine
(Módulo 07), the Auditor's `file_sampler` (Módulo 09), and the structural extractor (Módulo 08)
all consume. `docs/ROADMAP.md`'s Módulo 14 asks for a decoupled connector architecture (GitHub,
GitLab, Azure DevOps, VS Code, Terminal, PostgreSQL, SQL Server), but explicitly recommends
starting with GitHub — the simplest real mechanism — before generalizing. This delivery is scoped
to exactly that: GitHub, and only GitHub, following the same discipline ADR-0008/ADR-0012 already
established in this project (build the second real case first, generalize only when a third one
is genuinely needed).

**Confirmed while reading the code, not assumed**: `ContextEngine.build_context(repository_path:
Path)` and `file_sampler.sample_file_contents` are already fully agnostic of where the path came
from — neither needed to change at all. The only real gap was resolving, from a `Project`'s
config, a real local `Path` — whether that path already exists or needs to be produced by cloning
a GitHub repository first.

## Decision 1 — One Protocol, one implementation that resolves both cases internally

```python
class RepositorySource(Protocol):
    def fetch_local_path(self, project: Project) -> Path | None: ...
```

Deliberately **not** two swappable implementations selected by a platform-wide switch (unlike
`AIProvider`'s ADR-0012 selection). Which source applies is a **per-project** fact (a project has
either `repository_path` or `github_repo` set), not a platform-wide choice — a global
`REPOSITORY_SOURCE=local|github` switch wouldn't even be coherent, since a real deployment can
have both kinds of projects at once. `GitBackedRepositorySource` is the one concrete
implementation, branching internally: `github_repo` set → shallow-clone/sync; else
`repository_path` set → passthrough (validated to be a real directory); else → `None`.

The `Protocol` itself is still worth having, not a speculative wrapper: it exists for
testability (inject a fake without touching real git) and to preserve the separation of concerns
the Context Engine's own design already validated (resolving a path and scanning a path are
different responsibilities). This is not the single-implementer trap ADR-0008 rejected —
`GitBackedRepositorySource` has two real, concrete behaviors built together in this same
delivery, not one implementation justified by a hypothetical second one.

## Decision 2 — Shallow clone to a local cache, never a REST tree-walk

`git clone --depth 1` / `git fetch --depth 1` + `git reset --hard FETCH_HEAD` via `subprocess`,
mirroring the exact pattern `filesystem_context_engine.py:_recent_commits` already uses
(`shutil.which("git")`, `subprocess.run(..., capture_output=True, timeout=N, check=False)`,
catching `(OSError, subprocess.TimeoutExpired)`) — into `<repo_cache_dir>/<project.slug>`.
Returns the same `Path` type every other consumer already expects, which is exactly what makes
this additive: zero changes to `filesystem_context_engine.py`, `file_sampler.py`, or
`structural_graph_extractor.py`. A failed clone removes the partial checkout (`shutil.rmtree`)
rather than leaving a broken `.git` directory that would permanently fail every future sync
attempt for that project.

## Decision 3 — Token never persists to disk

Authentication is passed as a one-off `-c http.extraheader=AUTHORIZATION: basic <base64>` on the
`git clone`/`git fetch` invocation, never embedded in the remote URL. A URL-embedded token would
be written into the resulting checkout's `.git/config` — a secret at rest on disk indefinitely;
the header form is never persisted anywhere. The token is still visible briefly in the
subprocess's argv during the call itself — an inherent limitation of shelling out to the `git`
binary rather than a pure-library HTTP client — accepted and documented here, not hidden.

## Decision 4 — `github_repo` takes precedence over `repository_path`

`Project.github_repo: str | None` is additive alongside the existing `repository_path` field.
When both are set on the same project, `github_repo` wins — documented explicitly in both the
entity's docstring and `RepositorySource`'s implementation, not left as an implicit ordering
accident. `projects/<slug>/project.yaml` gains a mirrored `github_repo` key, loaded by
`config_loader.py` the same way `repository_path` already is.

## A test-isolation lesson from building this

The first version of the end-to-end test (`test_run_audit_resolves_a_github_repo_project_end_to_end`)
set `github_repo` on the shared `"default"` test project — the same project every other test
module in the suite reuses for its own `repository_path`-based scenarios. Because `github_repo`
now takes precedence, that one test silently broke a completely unrelated, previously-passing
dashboard test (`test_audit_runs_and_audit_run_detail_pages_render`) later in the same suite run,
by making its `repository_path`-configured project resolve through GitHub instead (and fail,
since nothing mocked a real clone there). Fixed by giving the new test its own dedicated
project slug instead of reusing `"default"`. Worth remembering for any future test that sets a
precedence-bearing field on the shared `"default"` project: this suite's `"default"` project
persists for the whole test session, so a field that changes *resolution behavior* (not just
adds data) can leak into unrelated tests exactly like this.

## Consequences

- Additive only: one new Protocol, one new entity field + migration
  (`7857f090759c_add_project_github_repo`), one new `infrastructure/vcs/` module, two new
  `Settings` fields (`github_token`, `repo_cache_dir`), one new `container.py` factory. Every
  existing `repository_path`-only project behaves identically (verified: the full existing test
  suite passes unmodified).
- `demand_service.run_pipeline_for_demand` and `audit_service.run_audit` both now resolve through
  `RepositorySource` instead of reading `project.repository_path` directly — the only two real
  callers of a project's repository today.
- `audit_service`'s "nothing to audit" failure message was generalized from "no repository_path
  configured" to "no repository configured or repository unreachable", since `None` from
  `RepositorySource` now also covers a failed GitHub clone, not just an unset field.

## Explicitly rejected / deferred

- **GitLab, Azure DevOps connectors.** Deferred, per the roadmap's own suggested order — build
  exactly once GitHub proves the shape works, not speculatively alongside it.
- **Database connectors (PostgreSQL/SQL Server) and IDE/CLI integrations (VS Code, Visual
  Studio, Terminal).** Explicitly a different port/concern per the roadmap's own analysis (a
  `DatabaseIntrospectionPort` for the Database Engineer specialist; IDE integrations are an
  *inbound* channel calling the existing `POST /api/demands`, not a repository-reading concern at
  all) — out of scope here, not attempted.
- **Reading repository content via the GitHub REST API** (tree/blob endpoints) instead of
  cloning. Rejected — it would return a fundamentally different shape (remote tree structure,
  paginated) that `FilesystemContextEngine`/`file_sampler`/`structural_graph_extractor` would all
  need bespoke handling for, discarding exactly the "ContextEngine never needs to know where the
  path came from" property a shallow clone gets for free.
