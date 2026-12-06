---
titulo: "Azure DevOps support in GitBackedRepositorySource"
status: Implemented
date: 2026-09-18
---

# ADR-0024 — Azure DevOps Support in `GitBackedRepositorySource`

**Scope:** PsyCortex (`infrastructure/vcs/git_repository_source.py`, `config.py`,
`container.py`, `infrastructure/security/credential_store.py`)
**Status:** Implemented (2026-09-18)
**Date:** 2026-09-18

## Context

`Project.github_repo` + `GitBackedRepositorySource` (ADR-0014, Módulo 14) only ever supported
GitHub's `owner/repo` shorthand, cloned via a fixed `https://github.com/{repo}.git` template. A
user pasted a real Azure DevOps repository URL
(`https://dev.azure.com/<org>/<project>/_git/<repo>`) into that same field — the only clone
attempt this could ever produce was `https://github.com/https://dev.azure.com/....git`, silently
malformed, always failing with no visible error (`fetch_local_path`'s "never raise" contract
degrades any failure to `None`). Separately, `git` itself wasn't installed on the machine running
this session — install it (git-for-windows, official installer, silent install) was a
prerequisite for either GitHub or Azure DevOps cloning to work at all here, independent of this
ADR's own scope.

## Decision 1 — Detect Azure DevOps by URL shape, don't add a second Project field

`github_repo` now accepts either its original "owner/repo" shorthand (no scheme -> GitHub, via
`url_template`, unchanged) or a full `https://...` URL (any host — cloned as-is, no template
formatting). Host-specific behavior (which auth header to attach) is decided by parsing that URL's
hostname (`dev.azure.com` / `*.visualstudio.com`), not by a new `azure_devops_repo` field.
Rejected alternative: a dedicated field + a platform-wide or per-project "which host" selector —
more schema, more migration, more API surface, for a distinction the URL itself already encodes
unambiguously. The Project field name (`github_repo`) predates this and wasn't renamed — a
rename buys nothing beyond what the class's own docstring already documents, and would touch the
DB column, the API schema, and every existing caller for no behavior change.

## Decision 2 — A separate credential, not reuse of `github_token`

Added `AZURE_DEVOPS_PAT` (`Settings.azure_devops_pat`, same DPAPI-encrypted-DB-with-.env-fallback
path as every other secret since ADR-0022) rather than overloading `github_token` for both hosts.
The two hosts use materially different auth conventions (GitHub: `x-access-token:<token>` as the
Basic-auth username; Azure DevOps: empty username, PAT as the password) and are almost always
different literal secrets a user manages separately in practice — collapsing them into one field
would make it impossible to have working credentials for both a GitHub and an Azure DevOps
project on the same deployment at once.

## Decision 3 — Unauthenticated clone attempt for any other host

A full URL whose host isn't recognized as Azure DevOps clones with no auth header at all (works
for a public repo, fails cleanly — same "degrade to None, never raise" contract — for a private
one). Rejected: erroring out on an unrecognized host. A public repo on GitLab, Bitbucket, or a
self-hosted git server already works today with zero extra code — refusing that case would be
strictly worse for a plausible user with no actual technical reason behind the refusal.

## Consequences

- `_sync_github_clone` renamed to `_sync_remote_clone` (still `fetch_local_path`'s only private
  helper); URL/auth-header construction extracted into `_clone_url_and_auth_header` so the two
  host conventions live in one obvious place instead of branching inline.
- `tests/unit/test_git_repository_source.py`'s existing GitHub-shorthand tests are unaffected —
  `github_repo="origin"` (no scheme) still resolves through the exact same `url_template` path.
  Those tests (and every other `git`-dependent test file) were previously skipped in this
  environment for lack of a `git` binary; installing it as part of this same change turned them
  from skipped to passing, incidentally confirming this refactor didn't regress the GitHub path.
- `.env.example` updated with `AZURE_DEVOPS_PAT` in the same change.

## Explicitly rejected / deferred

- **A dedicated `azure_devops_repo` Project field.** Rejected — see Decision 1.
- **Reusing `github_token` for both hosts.** Rejected — see Decision 2.
- **GitLab/Bitbucket-specific auth conventions.** Not implemented — only GitHub and Azure DevOps
  have a recognized-host branch today; any other host clones unauthenticated only.
