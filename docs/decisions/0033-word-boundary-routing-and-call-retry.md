---
titulo: "Whole-word routing match + one retry on a transient AIProvider failure"
status: Implemented
date: 2026-09-20
---

# ADR-0033 — Whole-Word Routing Match + One Retry on a Transient Call Failure

**Scope:** DifSec (`application/specialist_selector.py`, `application/committee_service.py`,
`application/specialist_runner.py`)
**Status:** Implemented (2026-09-20)
**Date:** 2026-09-20

## Context

User-reported: a correction demand's implementer roster came back with 5 specialists
(`code-reviewer`, `compliance-engineer`, `database-engineer`, `devops-engineer`,
`documentation-architect`) where only 3 were actually relevant, making an already-slow
`claude_bridge`-backed reanalysis (ADR-0027) even slower. Traced to a real bug, not a judgment
call about relevance: `specialist_selector.select_specialists` and
`committee_service.determine_change_types` both matched keywords with a bare `keyword in haystack`
substring check.

Two confirmed false positives on the real demand: `documentation-architect`'s `"manual"` keyword
matched inside "manual**mente**" — the fixed phrase `_PASTED_DIFF_TRIGGER_PHRASE` ("revisão de
código via diff colado manualmente") that `code_review_service.py` writes into *every* pasted-diff
demand's description, so this specialist would false-trigger on literally every correction
submitted that way, regardless of content. `devops-engineer`'s `"cd"`/`"ci"` keywords matched
inside `CD_NIF`, `CD_TP_PESSOA`, `CD_TP_CADASTRAL` — routine Brazilian-Portuguese SQL column-name
prefixes ("código") all over this codebase's actual domain.

Separately, the same session observed the `claude_bridge` provider intermittently 500ing on a
single call, with the very next call (a different prompt, moments later) succeeding — a transient
blip, not a persistent outage, but `specialist_runner.execute_and_persist` had no retry at all: one
failed call permanently cost that specialist's perspective for the round.

## Decision 1 — Whole-word/phrase match, not substring

`specialist_selector.matches_keyword(haystack, keyword)` uses `re.search(r"\b" +
re.escape(keyword) + r"\b", haystack)` instead of `keyword in haystack`. `\b` treats `_` as a word
character, so `"cd"` still correctly does *not* match inside `"cd_nif"` — this only changes
matches against genuine standalone words/phrases, never text that happens to contain the keyword
mid-token. Both `select_specialists` (implementer routing) and `determine_change_types` (committee
change-type routing, same substring-match pattern) now share this one function — a single fix, not
two, since word-boundary correctness is the same property in both places.

Multi-word phrase keywords (`"pull request"`, `"revisão de código via diff colado manualmente"`)
still work: `\b` only needs a word/non-word transition at the very start and end of the whole
matched span, so a phrase with internal spaces matches correctly as long as it starts and ends on
real word boundaries in the haystack.

## Decision 2 — One retry, then the existing graceful-degradation path

`specialist_runner._complete_with_retry` wraps the `ai_provider.complete()` call: on failure, waits
`_RETRY_BACKOFF_SECONDS` (4s) and tries exactly once more before re-raising for
`execute_and_persist`'s existing `except Exception` handler (unchanged — still marks the execution
`FAILED`, still lets the round continue and consolidate around it). Capped at one retry, not more:
this already sits inside a multi-minute-per-call pipeline, and a genuinely broken provider (not a
transient blip) should still fail fast into the existing degradation path rather than compound
delay for a retry that won't help.

## Consequences

- No schema change, no new parameters on any public entry point other than the internal helper
  functions themselves — `select_specialists`/`determine_change_types`'s signatures are unchanged,
  only their matching semantics.
- Real-world effect on the reported demand: roster drops from 5 to 3 (`documentation-architect`
  and `devops-engineer` no longer false-trigger); `compliance-engineer`'s `"kyc"` keyword also
  stops matching `ADAPP_PESSOAS` (a substring collision, same as the other two) — if the team wants
  compliance-engineer reliably included for demands touching that table specifically, that needs an
  explicit keyword (e.g. `"adapp"`) or `always_include_in_committee_for`, not left to an accidental
  substring match.
- A round that hits a transient failure now takes ~4s longer per affected call (one retry) instead
  of losing that specialist's perspective outright — the common case observed in practice (a single
  isolated 500) now self-heals without needing "Refazer análise" (ADR-0032) afterward.

## Explicitly rejected / deferred

- **Removing/editing specific specialists' `trigger_keywords` one by one** (e.g. deleting
  `"manual"` from documentation-architect's list). Rejected in favor of the general word-boundary
  fix — it closes this exact class of bug everywhere at once, not just the two keywords caught
  this time; a future short/generic keyword added to any specialist gets the same protection for
  free.
- **More than one retry, or exponential backoff.** Deferred — a single retry after a short fixed
  pause matched every transient failure observed so far; revisit only if a real case shows a
  transient failure that needs a longer gap or a second retry to recover from.
