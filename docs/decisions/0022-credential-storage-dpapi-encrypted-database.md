---
titulo: "Credential storage: DPAPI-encrypted database table, .env as fallback"
status: Implemented
date: 2026-09-18
---

# ADR-0022 — Credential Storage via DPAPI-Encrypted Database Table

**Scope:** PsyCortex (`config.py`, `infrastructure/security/` (new), `infrastructure/db/models.py`,
one Alembic migration, `scripts/manage_credentials.py` (new))
**Status:** Implemented (2026-09-18)
**Date:** 2026-09-18

## Context

Every secret this platform needs (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `NEO4J_PASSWORD`,
`GITHUB_TOKEN`, `AUTH_PASSWORD`) lived in `.env` as plaintext — readable by anything with
filesystem access, trivially included in a backup/copy of the project directory, and one `cat`
away from ending up in a log or a screen share. The user asked for these to live in the database
instead, encrypted.

## Decision 1 — Windows DPAPI, not a symmetric key in an env var

The obvious alternative (Fernet/AES with a `PSYCORTEX_MASTER_KEY` env var) just relocates the
same problem one level up: now there's a *different* secret in `.env` that decrypts everything
else, with no material improvement — anyone who could previously read `.env` for the API keys
can now read it for the master key instead. DPAPI (`infrastructure/security/dpapi.py`,
`CryptProtectData`/`CryptUnprotectData` via `ctypes`) derives its key from the Windows
machine/account's own secret store — there is no master key file or env var to generate, back
up, rotate, or leak. Used with `CRYPTPROTECT_LOCAL_MACHINE`, any local account can decrypt
(not just the account that encrypted), which matches `scripts/windows-service.ps1` — the app may
run as a Windows Service under a different account than whoever seeds credentials interactively.
Trade-off accepted: the encrypted blobs are only meaningful on this machine, which is fine —
credentials were never meant to be portable, and `psycortex.db`/its backups already aren't
portable secrets-safe today either way.

## Decision 2 — DB overlays `.env`, doesn't replace it

`config.get_settings()` still builds `Settings()` from `.env`/environment first (unchanged), then
overlays any value found in the new `credenciais` table on top
(`infrastructure/security/credential_store.py:load_credential_overlay`). A credential with no row
in the DB falls back to its `.env` value exactly as before. This means: no migration is required
before the app can start (a fresh clone with only `.env` populated works exactly as it always
has), and moving a given secret into the DB is a one-key-at-a-time, reversible operation via
`scripts/manage_credentials.py set/delete` — never an all-or-nothing cutover.

## Decision 3 — Raw SQL for the read path, not the ORM `Session`

`load_credential_overlay` opens its own short-lived `sqlalchemy.create_engine(database_url)`
connection and runs a plain `SELECT`, instead of going through
`infrastructure/db/base.py`'s `SessionLocal`. `db/base.py` imports `psycortex.config.get_settings`
at module load time to build its engine (`engine = make_engine()`); routing the overlay through
that module from inside `get_settings()` itself would create a real import cycle
(`config -> credential_store -> db.base -> config`, re-entering `get_settings()` mid-call). A
throwaway connection used once at process startup (before `@lru_cache` caches the result) has no
measurable cost and keeps `config.py`'s "single seam for configuration" contract intact. Writes
(`scripts/manage_credentials.py`) go through the normal ORM `Session`/`CredentialModel` — no
cycle risk there since scripts aren't imported by `config.py`.

## Decision 4 — No domain entity, no `ProjectRepository`-style port

`CredentialModel` (`infrastructure/db/models.py`) has no corresponding `domain/entities.py`
dataclass or `domain/ports.py` Protocol, unlike every other table in this schema. This is
deliberate: every other model backs a pipeline/business object a use-case operates on; a
credential is deployment infrastructure the *platform* consumes at startup, structurally closer
to `Settings` itself than to a `Project` or `Demand`. Adding a port/repository pair for it would
be abstraction with no second implementation ever going to exist.

## Consequences

- Additive only: one new table (`credenciais`), one new `infrastructure/security/` package, a
  handful of lines in `config.py`. No existing test's behavior changes — every test already runs
  with an empty/no `credenciais` table, which degrades to pure-`.env` behavior identically to
  before this ADR.
- `scripts/manage_credentials.py migrate-from-env --scrub-env` moves the five known keys from
  `.env` into the DB and blanks their `.env` values, only after a verified decrypt round-trip —
  it refuses to touch `.env` if the DB write can't be read back correctly.
- Windows-only (`ctypes.windll`). Acceptable — this deployment targets Windows exclusively (see
  README's "Run as a Windows Service" section); a cross-platform dev environment would need a
  different `infrastructure/security/dpapi.py` implementation, not attempted here.

## Explicitly rejected / deferred

- **Symmetric key (Fernet) in a new env var.** Rejected — see Decision 1; doesn't remove the
  "one secret unlocks everything, stored in a plaintext file" problem, just moves it.
- **Making the DB the only source (no `.env` fallback).** Rejected — would force a hard
  migration-before-boot ordering with no confirmed need for it; the overlay model gets the same
  end state at the user's own pace, per key.
- **Admin UI / API endpoint for credential management.** Not asked for; `scripts/
  manage_credentials.py` covers today's need (a human with shell access on the box). Worth
  revisiting only if a non-technical operator needs to rotate credentials without shell access.
