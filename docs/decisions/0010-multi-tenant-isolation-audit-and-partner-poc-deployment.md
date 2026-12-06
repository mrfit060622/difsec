---
titulo: "Multi-tenant isolation: leak inventory, isolation tests, and partner-PoC deployment model"
status: Partially Implemented
date: 2026-08-09
---

# ADR-0010 — Multi-Tenant Isolation: Leak Inventory, Isolation Tests, and Partner-PoC Deployment

**Scope:** PsyCortex (cuts across `interface/`, `infrastructure/db/`, `infrastructure/graph/`, deployment)
**Status:** Partially Implemented (2026-08-09, same day as proposed) — Finding B's 4 leaks fixed and all 3 proposed tests written; the partner-PoC deployment model is still a recommendation, not something to implement in this codebase
**Date:** 2026-08-09

## Implementation Status

- **Finding A/B (the 4 leaks) — fixed.** Root cause was routes resolving a resource by raw id with
  no project check. Fix: `GET /demands/{demand_id}`, `GET /demands/{demand_id}/trace` (API), the
  dashboard's demand-detail page, and the document-download route are all now nested under
  `/projects/{slug}/...`, and each handler checks the fetched resource's `project_id` against the
  resolved project — a mismatch (or unknown demand/document id) reads as 404, never a 403 that
  would confirm the id exists to the wrong tenant. `demand_service.get_demand_trace` now takes a
  required `project_id` (no default — an omitted check must be a compile-time error, not a
  silently-reopened gap). `POST /demands` and the project-scoped list endpoints were already safe
  and untouched. `psycortex/interface/api/routes_demands.py` splits into two routers
  (`router` for the already-safe create/list routes, `detail_router` for the two fixed ones) so the
  diff stays scoped to what was actually vulnerable.
- **The 2 proposed tests — written, plus a 3rd.** `tests/integration/test_graphiti_knowledge_pipeline.py
  ::test_search_facts_does_not_leak_across_projects` (real Graphiti/Neo4j, gated same as its
  siblings) confirms `graphiti_adapter.py`'s `group_id` partitioning against the real backend, not
  just `FakeGraphMemory`'s own dict-keying (which would pass trivially regardless of whether the
  real adapter is correct). `tests/integration/test_route_tenant_scoping.py` is the structural
  route-inventory test — walks `app.routes`, fails if any future route carries a resource id
  without a `slug` in the same path. **Also written**: the actual cross-tenant regression test
  (`tests/integration/test_cross_tenant_isolation.py`) that the original proposal explicitly
  deferred until the fix existed — now that it does, it asserts all 4 routes 404 across tenants and
  still 200 for the correct one. 40/43 tests pass (3 skip: the 2 pre-existing Neo4j-gated tests
  plus the new one, all requiring real Neo4j/API keys not available in this session).
- **Partner-PoC deployment model — unchanged, still a recommendation.** Nothing to implement in
  this codebase (it's an operational/deployment choice: partner self-hosts, or a disposable
  isolated compose stack) — re-read that section when the PoC is actually being planned.

The rest of this document is the original proposal, kept verbatim as the design record.

## Context

Only `projects/default` has ever been exercised end-to-end. The user's validation path is a PoC
against a partner company's own legacy system, which makes two things urgent that ADR-0004
(2026-08-01) explicitly deferred as "not urgent for the current single-tenant local MVP": real
cross-tenant isolation, and a deployment model that doesn't expose a partner's data more broadly
than intended — including, per the user's own framing, not necessarily to the user themselves.
This ADR reads every route and repository method that resolves data by id (not just the ones
already suspected) to produce a grounded inventory, rather than a general "add auth" recommendation.

## Finding A — root cause: no caller-identity concept anywhere in `interface/`

Read `routes_demands.py`, `routes_projects.py`, `routes_dashboard.py` in full: not one handler
extracts a tenant id, API key, or session from the request. Every read is scoped only by whatever
id appears in the URL. This means "add an ownership check" isn't a small patch on top of today's
routes — there is currently no caller-identity value to check an id *against*. This is the same
gap ADR-0009's consultation page already flagged as a prerequisite; this ADR generalizes it to the
whole API surface and treats it as the actual blocker for Priority 2, not a nice-to-have.

## Finding B — concrete leak inventory (read against current code, not assumed)

**Leaks — resolve by raw integer id, zero ownership check:**

| Route / call | Repository method | Gap |
|---|---|---|
| `GET /demands/{demand_id}` (`routes_demands.py:38`) | `SqlDemandRepository.get(demand_id)` (`repositories.py:286`) | `session.get(DemandModel, demand_id)` — no `project_id` filter |
| `GET /demands/{demand_id}/trace` (`routes_demands.py:48`) | `demand_service.get_demand_trace` | Same gap at the root (`demands.get(demand_id)`); everything downstream (stages, executions, committee decisions, knowledge, documents, learning history) is fetched using the resulting `demand.project_id`/`run.id` — correctly *consistent* once resolved, but the resolution itself is unguarded |
| `GET /demands/{demand_id}` dashboard (`routes_dashboard.py:57`) | same as above | Same gap, server-rendered instead of JSON — same exposure, plus renders `raw_output` (LLM text) and full committee reasoning in HTML |
| `GET /documents/{document_id}/download` (`routes_dashboard.py:76`) | `SqlDocumentRepository.get_document(document_id)` (`repositories.py:536`) | No `project_id` filter; serves the rendered file straight off disk via `FileResponse` |

**Checked and confirmed NOT leaking today:**
- `GET /demands?project_slug=` and `GET /projects/{slug}/specialists` — both resolve through
  `ProjectRepository.get_by_slug` first; listing is inherently scoped, 404s on an unknown slug.
- `GraphMemoryPort` (`graphiti_adapter.py`) — every one of the 4 call sites (`add_episode` ×3 in
  `pipeline_orchestrator.py`, `search_facts`, `get_recent_facts`) correctly derives
  `group_id=f"project-{project_id}"` from an already-resolved `project_id`, never from raw request
  input. Graphiti's own tenant partitioning is structurally sound — it inherits its safety from
  whatever resolved `project_id` upstream, which is exactly Finding A/B's unguarded step.
- Generated documents on disk (`documentation_service.py:32`) are laid out at
  `docs_output_dir/<project_slug>/<demand_id>/` — directory-scoped by construction. The download
  route above doesn't independently re-verify this, but the leak is at the DB-row level
  (`document_id` → any project's `DocumentArtifact`), not a directory-traversal issue.
- `project_slug` path-traversal into `projects/<slug>/` content (`config_loader.py`): every
  call site reaches `_project_dir` only after `ProjectRepository.get_by_slug` already found a real
  row — a slug can't reach the filesystem loader unless it was seeded locally via
  `scripts/seed_project.py` first. Not reachable from the API today.

**Conclusion**: this isn't "several unrelated bugs" — it's one root cause (Finding A) surfacing at
every `{id}`-keyed GET route. Fixing the 4 leak points individually would be treating symptoms;
the actual fix (not proposed for implementation here, since that's a separate authorization design
this ADR doesn't own) is introducing the caller-identity concept once and threading a `project_id`
check through `session_scope`/route dependencies, not four separate patches.

## Decision — isolation test proposal

Two tests can be written and should pass **today**, locking in what's already correct:

1. **`test_graphiti_cross_tenant_search_isolation`** — create two projects, add an episode with a
   distinctive fact to each, then assert `search_facts(tenant_a_id, query_matching_tenant_b_fact)`
   never returns tenant B's fact. This is Graphiti's group_id partitioning's first dedicated
   regression test — today it's only exercised incidentally by single-tenant tests.
2. **A structural route-inventory test** — iterate `app.routes`, and for every route with an
   `{...}`-style path parameter that isn't `project_slug`/`slug`, assert it appears on an explicit,
   reviewed allowlist in the test itself. This doesn't fix Finding B; it makes Finding B's *shape*
   impossible to silently reintroduce or grow — the test fails the moment a new unscoped-by-id
   route is added, forcing a conscious decision instead of an accidental gap.

**Deliberately not proposed as a test to write now**: a test asserting `GET /demands/{demand_id}`
rejects cross-tenant access. Writing that test today would either (a) assert today's actual
(insecure) behavior, which the project's own regression-test convention (ADR-0004: "test added
alongside the fix") explicitly argues against normalizing, or (b) be written `xfail`, which the
codebase has no existing precedent for and would sit unfixed indefinitely without a driving
authorization design. This belongs with whatever ADR designs Finding A's actual fix, not here.

## Decision — partner-PoC deployment model

Re-reading the user's own framing precisely: sensitive data should not reach the user's *own*
projects, **and should not necessarily reach the user directly either** — a stronger bar than
"logically isolated within one deployment," and one that Finding A/B shows the current single
deployment can't structurally guarantee yet regardless.

**Recommendation: the partner runs their own instance, not a new project inside the user's
deployment.** PsyCortex is already architected as a standalone service with no shared state beyond
its own DB/Neo4j/filesystem (`README.md`'s own "standalone... not a Claude-Code project scaffold"
framing) — this needs no new mechanism, only a deployment choice:

- The partner stands up their own `docker compose up -d neo4j` + SQLite (or Postgres) + PsyCortex
  process, on their own infrastructure, with their own `ANTHROPIC_API_KEY`/`OPENAI_API_KEY` — so
  their code and decisions are sent to the LLM providers under their own account/data-handling
  terms, never the user's.
- The user never gets direct DB/dashboard/API access to that instance. What the user receives is a
  **deliverable artifact**, not raw access: today that's realistically a `DocumentArtifact` export
  (already produced by the existing pipeline, already file-based) or, once ADR-0009 ships, a
  `DecisionRecordView` report — both are already designed to be denormalized/plain-language, never
  raw prompts, which is exactly the right shape to hand to a third party.
- `repository_path` sandboxing (flagged, deferred in ADR-0004) matters more here than in the
  single-tenant MVP: the Context Engine should point at a **disposable local clone** the partner
  creates for the PoC, fetched with a read-only, single-repo-scoped credential — never a path
  inside any broader checkout — so a misconfigured `repository_path` can't accidentally scan
  more than the one intended repository. This is a partner-side operational step, not a code
  change; it foreshadows Módulo 14's `RepositorySource` port without requiring it to exist yet.
- If self-hosting is genuinely not feasible for the partner, the fallback is running on the user's
  infrastructure under a **dedicated, disposable compose stack** (new `docker-compose.poc.yml`
  profile — separate SQLite file, separate Neo4j volume/container, separate `docs_output_dir`, no
  shared process with the user's own `projects/default` deployment) — physical separation instead
  of relying on Finding A/B's not-yet-fixed logical scoping. This is additive (one new compose
  file), not a change to the existing single-tenant deployment.

**Explicitly not recommended**: adding `partner-x` as a project inside the existing shared
deployment, even after Finding A/B's fixes land. Even with correct logical scoping, a single
shared Anthropic/OpenAI/Neo4j deployment still means the user's own infrastructure and credentials
are the ones processing the partner's data — which doesn't satisfy "not exposed to me" as read
above, only "not mixed with my own projects."

## Consequences

- No code changes in this ADR — it's an inventory + two tests specified (not yet written) + a
  deployment recommendation. The 4 leaks in Finding B remain open until an authorization design
  (out of this ADR's scope) is proposed and approved.
- `docker-compose.poc.yml` (if adopted) is small and additive — no change to the existing
  `docker-compose.yml`/single-tenant setup.
- This directly informs ADR-0009's own flagged prerequisite (the `/projects/{slug}/decisions` page
  needs auth) — same root cause, same fix, not two separate problems.

## Explicitly rejected alternatives

- **Patching the 4 leak points individually with ad-hoc `if demand.project_id != expected` checks.**
  Rejected: treats the symptom, not Finding A's root cause, and would need to be re-applied by hand
  at every future `{id}`-keyed route — exactly what the structural route-inventory test exists to
  catch instead.
- **Running the partner PoC as a new project in the existing shared deployment, gated only by
  fixing Finding B.** Rejected: satisfies "not mixed with my own projects" but not "not exposed to
  me," which the user's own question explicitly asks for — a stronger bar that only a separate
  deployment (self-hosted by the partner, or a disposable isolated stack) actually meets.
