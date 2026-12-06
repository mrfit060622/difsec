---
titulo: "AI cost-orchestration, Etapa D — selective Committee triage"
status: Implemented
date: 2026-08-22
---

# ADR-0020 — AI Cost Orchestration, Etapa D: Selective Committee Triage

**Scope:** PsyCortex (`config.py:Settings.committee_selective_triage_enabled`,
`infrastructure/llm/prompt_builder.py:build_triage_prompt`, new
`application/triage_service.py`, `application/pipeline_orchestrator.py:_run_committee_stage`)
**Status:** Implemented (2026-08-22) — design proposed and confirmed with the user (entry point,
default-off) before any code was written, per their explicit instruction for this Etapa.
**Date:** 2026-08-22

## Context

`committee_service.convene_roster` convenes *every* specialist eligible for a demand's matched
`change_types` — the union of `committee_convocation.yaml`'s per-change_type list and any
specialist whose own `always_include_in_committee_for` applies. As the roster of specialists grows
(Módulo 10) and Committee convocation gets more frequent, every eligible member runs regardless of
whether their specific expertise is actually implicated by a given demand's content — a
`documentation_change` demand still pays for every specialist matched to that change type, even one
whose concern (e.g. security) is clearly not engaged by that specific text. This Etapa adds a cheap
pre-filter, off by default, that a human can turn on and compare cost/quality against the
unfiltered baseline.

## Decision 0 — Corrected entry point from the original spec

The original task text placed this stage "after routing, before specialist_execution." That's the
wrong seam: routing (`select_specialists`/`trigger_keywords`) and Committee convocation
(`convene_roster`/`committee_convocation.yaml`/`always_include_in_committee_for`) are two
unrelated mechanisms in this codebase, and convocation depends on knowing who implemented the
demand (the self-review exclusion), which is only known after specialist_execution runs. Confirmed
with the user before implementing: this Etapa's triage narrows the Committee's roster specifically,
so it belongs inside `pipeline_orchestrator._run_committee_stage`, right after
`convene_roster()` computes the eligible roster and right before `committee_service.convene()`
spends real calls on it.

## Decision 1 — Mandatory floor is absolute; only the discretionary remainder is triageable

`triage_service.split_mandatory_and_discretionary(roster, change_types)` re-derives, per specialist
already in the eligible roster, whether it joined via `always_include_in_committee_for` matching
one of the demand's `change_types` (mandatory — e.g. `security-engineer`/`compliance-engineer` for
`code_change`) or only via `committee_convocation.yaml`'s plain specialists list (discretionary).
`select_triaged_roster` never sends the mandatory subset to the LLM at all — it's folded back into
the final roster unconditionally, regardless of what the triage call decides. This directly honors
the user's own stated constraint: a specialist required for regulatory reasons (compliance) is
never subject to a cost-driven judgment call, only specialists whose participation was already a
soft/heuristic keyword match.

## Decision 2 — A synthetic, fixed-economy-tier identity — not a real project specialist

`triage_service._DEFAULT_TRIAGE`, mirroring `pipeline_orchestrator._DEFAULT_MENTOR`'s existing
pattern: a `SpecialistDefinition` that isn't loaded from any `projects/<slug>/specialists/*.md`
file, `model_tier="economy"` hardcoded. This reuses Etapa C's tier-routing mechanism
(`model_tiers.yaml`) with zero new plumbing — the triage call automatically routes to Haiku
(Anthropic) or `gpt-5.6-luna` (OpenAI) the moment the feature is enabled, and its
`SpecialistExecution` row (attached to the Committee stage, not a new `StageType`) is already
covered by Etapa A's cost dashboard. No per-project override of the triage persona was added
(YAGNI, same discipline as ADR-0008/0019) — its job is a mechanical relevance judgment over
role/expertise, not domain knowledge a project would need to customize.

## Decision 3 — Fail-open: any ambiguity or failure keeps the full roster

`select_triaged_roster` never raises and is structured so every failure path returns `roster`
unchanged (today's behavior):
- No discretionary candidates at all → the LLM call is skipped entirely (nothing to save by
  calling), not just defaulted after a wasted call.
- The provider call fails, or the response isn't valid JSON → keep everyone.
- `keep_specialist_keys` is present but not a list of strings → keep everyone.
- Any returned key isn't one of the actual discretionary candidates (a hallucinated key) → keep
  everyone, on the theory that a model that got the candidate list wrong can't be trusted on which
  ones to drop either.
- A **well-formed, entirely valid** response — including an empty `keep_specialist_keys` list — is
  honored as-is, even down to zero discretionary reviewers: that's the actual cost-saving case this
  Etapa exists for, not something to second-guess once the response has passed validation.

This mirrors the "never raise for enrichment/optimization data" contract `ContextEngine`/
`RepositorySource`/`evolution_service` already follow — triage is an optimization, and a bug in an
optimization must never degrade correctness (a missed relevant reviewer) worse than simply not
running the optimization at all.

## Decision 4 — Default off, one config flag, no per-project override yet

`Settings.committee_selective_triage_enabled: bool = False`. Today's full-convocation behavior is
byte-identical until a human explicitly opts in — confirmed with the user before implementation, so
cost/quality can be compared deliberately (turn it on, watch Etapa A's dashboard and Committee
verdict quality over some real demands, decide) rather than every existing deployment silently
shifting behavior the moment this ships. Platform-wide (`.env`), not per-project — same rationale
`AI_PROVIDER`/`COMMITTEE_ROUND_CAP` already use; a per-project toggle is a natural extension if a
real need for project-specific risk tolerance shows up, not built speculatively now.

## Consequences

- Additive: one new Settings field, one new prompt-builder function (reuses the
  `cacheable_system_prefix` mechanism from ADR-0018 for free — the triage instructions don't
  depend on the demand), one new `application/triage_service.py`, a 4-line conditional insertion
  in `_run_committee_stage`. No existing function's signature changed.
- New tests: `tests/unit/test_triage_service.py` (8 cases — mandatory/discretionary split, keep
  subset, empty-keep-still-keeps-floor, skip-call-when-floor-only, and every fail-open path:
  malformed JSON, wrong shape, hallucinated key, provider exception), 4 new cases in
  `tests/unit/test_prompt_builder.py`, 2 new integration cases in
  `tests/integration/test_pipeline_orchestrator.py` (flag off → full roster, mandatory specialist
  never called via triage; flag on → discretionary member dropped and genuinely never called,
  mandatory member always kept). Full suite: 120 passed, 3 skipped (same pre-existing Neo4j pair).
- **Validated against the real Anthropic API** (2026-08-22, same day) — one live call to
  `select_triaged_roster` (not a mock, the actual production function) against a roster of
  `security-engineer` (mandatory, `always_include_in_committee_for=["code_change"]`),
  `code-reviewer`, `chief-architect`, `database-engineer` (all three discretionary), for a small,
  low-risk demand ("update the health-check endpoint to return build version metadata"). Result:
  the real model kept only `code-reviewer` from the discretionary set, with sound stated
  reasoning ("no architectural decisions... no database modifications") — `security-engineer` was
  folded back in regardless, confirming the mandatory floor holds against real model output, not
  just scripted fakes. `model_used` came back `claude-haiku-4-5-20251001` and `provider_used`
  `"anthropic"` — confirms Etapa C's economy-tier routing and Etapa A's cost/provider capture both
  work correctly for this new call site with zero extra wiring, exactly as Decision 2 predicted.
  Cost: 252 input + 143 output tokens (Haiku pricing) — a fraction of a cent for the validation
  call itself. Also incidentally confirmed `json_extract.py`'s "first fenced block, ignore
  anything after" parsing strategy earns its keep here: the real model appended an unrequested
  prose "Rationale" section after the JSON block, and extraction still succeeded cleanly.

## Explicitly out of scope (belongs to a later Etapa, or was rejected)

- **Per-project triage policy/persona override.** Rejected for now — see Decision 2.
- **Turning the flag on by default.** Rejected — see Decision 4; the user explicitly chose
  off-by-default so the comparison stays deliberate.
- **Batch API for the Auditor** (Etapa E) — unstarted, untouched by this Etapa.
