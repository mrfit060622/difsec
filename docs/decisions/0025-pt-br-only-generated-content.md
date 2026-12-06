---
titulo: "pt-BR as the only language for generated/demo-facing text"
status: Implemented
date: 2026-09-18
---

# ADR-0025 — pt-BR as the Only Language for Generated/Demo-Facing Text

**Scope:** PsyCortex (`infrastructure/llm/prompt_builder.py`, `application/documentation_service.py`,
`application/*_service.py` error messages, `infrastructure/vcs/git_diff_reader.py`,
`infrastructure/vcs/git_repository_source.py`, `projects/*/templates/*.md.j2`, `frontend/src/**`)
**Status:** Implemented (2026-09-18)
**Date:** 2026-09-18

## Context

This platform is demoed and used in Brazilian Portuguese, but language was never actually pinned
anywhere: every specialist persona (`projects/<slug>/specialists/*.md`) is English prose with no
language instruction, every generated-document template (`projects/*/templates/*.md.j2`) had
English section headers, and a handful of user-facing error messages (git-diff review, repository
connection) were English. In practice the model usually inferred Portuguese from the demand text
it was given, but "usually" is not a contract — a stray English verdict, finding, or document
section reads as broken during a demo, not as a reasonable fallback.

## Decision 1 — Language is pinned once, in the prompt layer, not per specialist file

Added a language directive (merged into the existing `_STYLE_GUIDANCE` constant, alongside the
already-established no-em-dash rule) applied to every prompt that produces free-text prose:
specialist analysis, committee findings/justification, audit findings, and both mentor prompts
(daily study + post-delivery explanation/quiz). Rejected alternative: adding a language line to
each of the 15+ specialist `.md` persona files individually — that's 15+ places to keep in sync
and to remember to update for the 16th specialist; one shared constant in `prompt_builder.py`
covers every current and future specialist with zero per-file maintenance.

## Decision 2 — Static template/error text is translated by hand, not templated per-locale

`projects/*/templates/*.md.j2` (document headers like "Executive Summary", "Findings by
Severity"), `documentation_service.py`'s `DocumentArtifact.title` strings, and the handful of
English `ValueError`/diff-reader error messages were translated directly to Portuguese in place —
no i18n/locale-switching mechanism was introduced. Matches the existing precedent everywhere else
in this codebase (every frontend string, every other backend error message, is already
Portuguese-only with no language switch); this platform has exactly one deployment language today,
and building a locale system for a need that doesn't exist would be pure speculation. Enum *values*
(`AuditSeverity`: `low`/`medium`/`high`/`critical`, `CommitteeVerdict`, `StageType`, etc.) are left
in English — those are wire-format/API-contract identifiers other code compares against, storage
compares against, and DB rows already contain historically; only their *display* is translated,
via an inline Jinja2 label dict in the two templates that render severity (`audit_report.md.j2`
default and legacy-app), the same pattern the frontend's own `lib/i18n/labels.ts` already
established for exactly this "translate the value, don't rename the wire format" split.

## Decision 3 — Code comments stay in English; only what a person actually reads stays in scope

Two related but separate cleanup passes ran over this same change: removing the em dash character
(—, a previously-identified "looks AI-generated" tell, ADR/session-prior work) and translating
English to Portuguese. Both were scoped to genuinely user/demo-facing text — JSX content, template
bodies, generated document titles, API error messages — and deliberately left source code comments
and docstrings untouched (still English, still using em dashes where that reads naturally). A demo
audience never opens dev tools to read a `//` comment; translating 500+ internal comments for zero
visible benefit would be pure busywork carrying real risk of introducing a typo into documentation
future maintainers rely on.

## Consequences

- `git_diff_reader.py`'s ref-not-found/diff-read error messages and `git_repository_source.py`'s
  connection-diagnostic messages are now Portuguese — these are the exact strings the Settings
  page's "Testar conexão" button and the git-diff review submission form surface directly.
- `documentation_service.py`'s three `DocumentArtifact.title` f-strings (committee opinion, daily
  study, audit report) changed language and lost their em dash separator in the same edit — these
  titles are what the "Documentos gerados" list in the demand detail page links to.
- Test fallout, fixed in the same change: `tests/e2e/test_legacy_app_diagnosis_flow.py` and
  `tests/integration/test_audit_service.py` asserted the old English template output
  ("Executive Summary", "Critical"/"High"/"Medium", `"run #{id}"` in the title) — updated to
  assert the new Portuguese text instead, since asserting the old text would now be asserting a
  regression, not a guarantee.
- `projects/default/templates/{knowledge_entry,domain_doc,external_doc,spec_evaluation,adr}.md.j2`
  were translated too even though nothing in the current pipeline actually renders them yet (no
  `_render_and_persist` caller exists for these `DocType`s) — translated for consistency with the
  templates that *are* wired up, so wiring one up later doesn't silently reintroduce English.

## Explicitly rejected / deferred

- **A locale/i18n switching mechanism.** Rejected — see Decision 2. Nothing in this deployment
  needs a second language; building for that need before it exists is speculative.
- **Per-specialist-file language instructions.** Rejected — see Decision 1.
- **Translating source code comments/docstrings.** Rejected — see Decision 3.
- **Renaming `AuditSeverity`/`CommitteeVerdict`/`StageType` enum wire values to Portuguese.**
  Rejected — see Decision 2; these are stored data and API contract, not display text, and
  renaming them would be a breaking schema/API change for no user-visible benefit (display is
  already translated at the template/frontend layer).
