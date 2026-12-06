---
titulo: "Critical review pass: dashboard XSS, mentor traceability gap, layering, test isolation"
status: Accepted
date: 2026-08-01
---

# ADR-0004 — Critical Review Pass: Security, Traceability, Layering, Test Isolation

**Scope:** PsyCortex (engineering — the platform's own runtime, not generated project documentation)
**Status:** Accepted
**Date:** 2026-08-01

## Context

User asked for a critical, adversarial review of everything built so far, not a status check —
three parallel reviews (security, architecture/layering, roadmap-vs-code accuracy) were run
against the actual code rather than trusting prior session memory. The roadmap-vs-code audit
came back clean (all prior claims held up), but security and architecture found real issues.
This ADR records what was found and fixed.

## Findings and fixes

### 1. Dashboard stored XSS (High) — fixed

`psycortex/interface/web/templates/*.html.j2` are named with a `.html.j2` double suffix. Jinja2's
`select_autoescape()` (the implicit default `Jinja2Templates(directory=...)` uses) only matches
filenames ending in `.html`/`.htm`/`.xml` — `.html.j2` doesn't match, so autoescape was silently
off for the entire dashboard. `execution.raw_output` (raw Anthropic API text), `demand.title`/
`description` (submitted through a public, unauthenticated form), and every other interpolated
value were injected into the page unescaped. A prior session's docgen Markdown-export XSS fix
(`html=False` in the MarkdownIt parser) was real but only covered the document-export path, not
this one — the live dashboard was never actually checked.

**Fix:** `routes_dashboard.py` now builds `Jinja2Templates` from an explicit
`jinja2.Environment(..., autoescape=True)` instead of relying on filename sniffing. Mermaid's
`securityLevel` was also tightened from `"loose"` to `"strict"` (`base.html.j2`) as defense in
depth — loose mode lets Mermaid `innerHTML` its labels, so an LLM-generated graph label could
still be a second injection path even with template autoescape fixed. Regression test:
`tests/integration/test_dashboard.py::test_demand_title_with_html_is_escaped_not_injected`.

### 2. Mentor stage bypassed traceability (Medium-High) — fixed

Every other LLM call in the pipeline (implementer specialists, committee members) is persisted as
a `SpecialistExecution` row via `specialist_runner.execute_and_persist` — prompt, raw output,
model, usage, all queryable via `get_demand_trace()`. `mentor_service.run_mentor_stage` called
`ai_provider.complete()` directly instead, so the mentor's own LLM call left no execution record.

**Fix:** `run_mentor_stage` now takes `pipeline_repo`/`pipeline_stage_id` and routes through
`execute_and_persist` (role `SpecialistRole.ADVISOR`, since the Mentor is not the committee
reviewer). This surfaced a latent schema bug: `_DEFAULT_MENTOR`
(`pipeline_orchestrator.py`, used when a project's roster has no `technical-mentor` specialist)
has `id=None`, and `specialist_executions.specialist_id` was `NOT NULL` — inserting an execution
for the fallback mentor raised an `IntegrityError`. Migration `7c1f2a9d4e6b` makes that column
nullable (mirrors the existing `TechnicalDecision.responsible_specialist_id` pattern); domain
entity and SQLAlchemy model updated to `int | None`.

### 3. `documentation_service.py` imported Jinja2 directly (Medium) — fixed

`domain/ports.py:DocgenPort` exists specifically so `application/` never has to reach for a
templating engine directly, but it only covered the validate→parse→export step
(`DocgenPort.render`), not the earlier "template name + context → Markdown source" step — so
`documentation_service.py` built its own `jinja2.Environment` for that half, bypassing the seam
the port exists for.

**Fix:** added `DocgenPort.render_template(project_slug, template_name, context) -> str`,
implemented on `DocgenEngine` (which already owns `projects_root`). `documentation_service.py` no
longer imports `jinja2` and no longer takes a `projects_root` parameter (redundant with what
`DocgenEngine` already holds) — callers in `pipeline_orchestrator.py` updated accordingly.

### 4. `docgen`'s HTML exporter logo path (Low) — fixed

`HtmlExporter._logo_path()` resolved a relative `empresa.logo` against `config.base_dir` without
checking the result stayed inside it — a `../../../etc/hosts`-style value in `docgen.yaml` could
read an arbitrary file into the exported doc's `assets/logo/`. Blast radius was always small
(same actor already controls `docgen.yaml`), so this is hygiene, not a boundary fix.

**Fix:** a resolved *relative* logo path that escapes `base_dir` is now treated as absent
(`None`). An explicitly absolute path is left untouched — that's a deliberate admin choice (a
shared logo elsewhere), not a traversal.

### 5. Test suite had no DB isolation (Medium, hygiene) — fixed

There was no `tests/conftest.py` and no schema-creation step for tests — every test run wrote
directly into `data/psycortex.db`, the same file `DATABASE_URL` in `.env` points a real local run
at. By the time this was caught, that file held 341 demands / 991 specialist executions of
`model_used='fake-model'` fixture data with no way to tell it apart from a real run.

**Fix:** `tests/conftest.py` sets `DATABASE_URL` to a fresh per-session SQLite file under
`tests/.tmp_test_db/` (gitignored) before any `psycortex.infrastructure.db.base` import can bind
the engine to the real one, creates the schema from `Base.metadata` directly (not via Alembic —
acceptable simplification while there's only ever one linear migration history), and deletes the
file at session end. `data/psycortex.db`'s existing fixture rows were left as-is (not wiped) —
that's the user's local file and deleting it wasn't asked for; it just stops accumulating more.

## Explicitly not fixed — flagged for a product decision, not a bug fix

- **No authentication anywhere** (`psycortex/interface/`) — every route, including demand
  submission (real Anthropic spend) and document download, is open. Reasonable for the current
  single-tenant local MVP; a hard blocker before Módulo 14 (external integrations) or any
  network-exposed deployment. Not fixed here because "what auth model" is a product decision, not
  a defect with one obvious correct answer.
- **`Project.repository_path` has no sandboxing** — points the Context Engine and structural graph
  extractor at an arbitrary local directory, whose contents get read into LLM prompts and
  persisted. In the current trust model this doesn't cross a real privilege boundary (whoever can
  write `project.yaml` already has equivalent local filesystem access), so it wasn't treated as
  the same class of bug as items 1-4 — but it's the reason `RepositorySource` (Módulo 14) should
  land before `repository_path` can ever be set from an untrusted input (e.g. a web form instead
  of a config file).

## Consequences

- Migration `7c1f2a9d4e6b` must be applied (`alembic upgrade head`) — already run against the
  local `data/psycortex.db` as part of this change.
- `documentation_service.generate_committee_opinion_document` /
  `generate_daily_study_document` and `mentor_service.run_mentor_stage` changed signatures —
  no external callers exist yet (single orchestrator), so this is not a breaking change for
  anything outside this repo.
- 30/30 tests pass (29 pre-existing + 1 new XSS regression test).
