---
titulo: "Shared-credential HTTP Basic Auth for the whole app (dashboard + API)"
status: Implemented
date: 2026-08-09
---

# ADR-0015 — Shared-Credential HTTP Basic Auth

**Scope:** PsyCortex (touches `config.py`, `interface/auth.py` (new), `main.py`)
**Status:** Implemented (2026-08-09)
**Date:** 2026-08-09

## Context

`docs/decisions/0004-critical-review-security-and-traceability-fixes.md` flagged zero
authentication anywhere in `psycortex/interface/` as acceptable for the then-current single-tenant
local MVP, but a blocker before Módulo 14 or any network-exposed deploy. That flag is no longer
theoretical: real multi-tenant isolation (ADR-0010), an externally-consultable Auditor surface
(ADR-0009), and a GitHub repository connector (ADR-0014) all now exist in the same session, and
the deployment model the user already chose for a partner PoC (ADR-0010: self-hosted by the
partner) presupposes someone can actually lock that instance down first. This closes exactly that
gap — the critical item from `docs/ROADMAP.md`'s pendências list — and nothing else; broader scope
(Módulo 14's remaining connectors, Módulo 15, `RepositoryProvider`) was explicitly deferred by the
user in the same conversation that requested this.

## Decision 1 — One shared credential per deployment, not per-user accounts

A single `AUTH_USERNAME`/`AUTH_PASSWORD` pair gates the entire app. No user table, no login
sessions, no RBAC, no record of *who* accessed *what*. This matches the deployment model already
decided in ADR-0010 (one instance per organization, never shared across organizations) — the
problem being solved is "anyone who can reach this port reads everything," not "which team member
did what," which would be a materially larger feature (accounts, sessions, an access audit log)
with no confirmed requirement behind it yet. Worth revisiting if/when the compliance-audit
positioning needs to answer "who looked at this" as well as "what changed" — a real, plausible
future need, but not what was asked for in this delivery.

## Decision 2 — Disabled by default; enabled the moment `AUTH_PASSWORD` is set

`Settings.auth_password: str = ""` — empty means auth is off entirely, matching the "absent
config degrades to disabled, never an error" convention already used everywhere else in this
codebase (`github_token` empty → no auth header on clone; `repository_path`/`github_repo` both
unset → `RepositorySource` returns `None`). The local single-instance dev flow stays exactly as
frictionless as before this ADR; the moment someone sets a real password for a real deployment,
every route is gated with no separate feature flag to remember.

## Decision 3 — ASGI middleware, not `FastAPI(dependencies=[...])`

The first implementation attempt used `FastAPI(dependencies=[Depends(require_auth)])` — the
obvious "one place to wire it" mechanism, and what the original plan for this ADR called for.
**Caught while writing the test for it**: this does *not* cover `/docs`, `/redoc`, or
`/openapi.json` — FastAPI registers those as plain Starlette routes inside its own `setup()`,
outside the `APIRoute`/dependency-injection path that `dependencies=[...]` actually hooks into.
A request to `/docs` with no credentials returned 200, not 401, contradicting the very design
intent of "one point of enforcement, nothing to forget." Fixed by switching to
`BasicAuthMiddleware` (`interface/auth.py`, wired via `app.add_middleware(...)` in
`main.py:create_app`) — an ASGI middleware wraps every request before routing happens at all, so
it uniformly covers the dashboard, `/api/*`, and the auto-generated docs routes alike, with no
per-route-type exception to track. `/static` (today only `style.css`, no sensitive content) ends
up covered too as a side effect — simpler than the originally-planned deliberate carve-out, and
harmless since nothing sensitive lives there.

Credential check: parses the `Authorization: Basic <base64>` header directly (no
`fastapi.security.HTTPBasic`, since that ties naturally into the dependency-injection path this
ADR moved away from), compares via `secrets.compare_digest` (constant-time, avoids leaking
credential length/prefix through response-time differences).

## Consequences

- Additive only: two new `Settings` fields, one new `interface/auth.py` module, one
  `app.add_middleware(...)` call. Every existing test continues to pass unmodified — auth-disabled
  is the default every test in this suite already exercises without knowing it.
- `.env.example` and `README.md` updated; the same pass also backfilled a real documentation gap
  found while touching `.env.example` — `AI_PROVIDER`/`OPENAI_MODEL` (Módulo 12, ADR-0012) and
  `GITHUB_TOKEN`/`REPO_CACHE_DIR` (Módulo 14, ADR-0014) had been added to `config.py` earlier this
  session but never mirrored there.
- Scripts under `scripts/` (`submit_example_demand.py`, `seed_project.py`, etc.) call
  `application/` functions directly, in-process — none of them go through HTTP, so none are
  affected by this middleware either way.

## Explicitly rejected / deferred

- **Per-user accounts, login sessions, RBAC, access-audit logging.** Rejected for this delivery —
  see Decision 1. A real future need, not a confirmed one today.
- **`FastAPI(dependencies=[Depends(require_auth)])`.** Rejected after being partially built and
  found incomplete — see Decision 3. Kept here as a documented dead end so a future session
  doesn't rediscover the same gap the hard way.
- **OAuth/SSO.** Never seriously considered — no identity provider requirement exists, and it
  would be substantially more machinery than a single-organization-per-deployment model needs.
