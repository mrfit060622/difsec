---
titulo: "AI cost-orchestration, Etapa C — model-tier routing"
status: Implemented
date: 2026-08-22
---

# ADR-0019 — AI Cost Orchestration, Etapa C: Model-Tier Routing

**Scope:** PsyCortex (`domain/entities.py:SpecialistDefinition.model_tier`,
`infrastructure/config_loader.py`, `infrastructure/db/models.py` column + migration
`d7217ce7bdf2`, `infrastructure/llm/model_tiers.yaml` + `model_tier_loader.py`,
`container.py:get_model_tier_table`, `application/specialist_runner.py:_resolve_model_override`,
all 14 `projects/default/specialists/*.md`)
**Status:** Implemented (2026-08-22) — classification below was proposed, reviewed, and approved
by the user as-is (including the two `economy` entries beyond their own worked examples) before
any `.md` file was touched.
**Date:** 2026-08-22

## Context

Etapas A/B made cost observable and cut cost on repeated content via caching. Etapa C is the first
lever that changes *which model* answers a call at all — routing cheaper specialists to a cheaper
model, reserving the most capable (and expensive) model for roles where a wrong or shallow answer
is genuinely costly (security, compliance, architecture).

## Decision 1 — `model_tier` is a specialist-level property, applied uniformly to every call that specialist makes

Added to `SpecialistDefinition` (frontmatter field, DB column, default `"standard"`) rather than
scoped to one pipeline stage. `application/specialist_runner.py:_resolve_model_override` is called
from inside `execute_and_persist` — the one function every "call an LLM and persist a
SpecialistExecution" path already shares (specialist_execution, Committee verdicts, Auditor scans)
— so a specialist's tier applies consistently regardless of which stage is calling it, not just the
Committee round Etapa B focused on. This matches the classification's own logic: a specialist's
trustworthiness ceiling doesn't change between drafting an analysis and reviewing one.

## Decision 2 — `model_override` always wins; `"standard"` is a true no-op, never a duplicated default

Resolution order in `_resolve_model_override`: explicit `model_override` (existing field, unchanged
behavior) > `model_tiers.yaml[(active_provider, model_tier)]` > no override at all. Critically,
`model_tier="standard"` — the default every specialist gets when its frontmatter doesn't mention
the field, i.e. all 14 specialists in `projects/default/` today — is hardcoded to skip the
tier-table lookup entirely and resolve to `None`. This means `model_tiers.yaml` never has to
duplicate `ANTHROPIC_MODEL`/`OPENAI_MODEL`; there's exactly one place the "default" model lives.
It also means **this ADR's mechanism, on its own, changes nothing about what any specialist calls
today** — only actually assigning a specialist to `economy`/`premium` (Decision 4, pending review)
changes real behavior.

An unrecognized tier value (typo, or a tier with no `model_tiers.yaml` entry for the active
provider) degrades the same way as `"standard"`: no override, provider's default_model applies —
never an error, same "never raise for a routing/config gap" contract `RepositorySource`/
`ContextEngine` already follow.

## Decision 3 — Tier-to-model mapping is config, same shape as `model_pricing.yaml` (ADR-0017)

`infrastructure/llm/model_tiers.yaml`, loaded once via `container.py:get_model_tier_table()`. Same
"plain data file, not a port" rationale as ADR-0017 Decision 3 — no swappable-implementation story
exists for a lookup table with one real source. Ships with Anthropic `economy`→`claude-haiku-4-5`
and `premium`→`claude-opus-5`, and OpenAI `economy`→`gpt-4o-mini`; OpenAI's `premium` is
deliberately left unmapped (falls back to `OPENAI_MODEL`, same as `standard`) rather than guessing
an unverified "strongest current OpenAI model" name — flagged in the file's own header, same
placeholder-honesty precedent as `model_pricing.yaml`. `model_pricing.yaml` gained a `gpt-4o-mini`
entry so cost estimation (ADR-0017) keeps working once this tier is actually used.

## Decision 4 — Specialist classification (approved and applied)

Applied to `projects/default/specialists/`, 3 tiers matching the user's own worked examples for
`chief-architect`/`security-engineer`/`compliance-engineer` (premium) and
`support-triage`/`qa-engineer` (economy):

| Specialist | Proposed tier | Rationale |
|---|---|---|
| `chief-architect` | premium | Cross-cutting architectural judgment; a shallow call here propagates into every specialist that follows it. |
| `security-engineer` | premium | Always convened for `code_change`; a missed vulnerability is asymmetrically costly vs. the price difference. |
| `compliance-engineer` | premium | Always convened for `code_change`; PLD/AML regulatory stakes — the platform's own stated strategic niche. |
| `support-triage` | economy | Routing/triage judgment, high call volume potential, low individual stakes per call. |
| `qa-engineer` | economy | Well-bounded task (test coverage/edge cases against a known spec) — less open-ended judgment than the roles above. |
| `documentation-architect` | economy | Primarily summarization/formatting of already-decided work — errors are low-stakes and easy to catch/fix. |
| `technical-mentor` | economy | Runs once per demand (lowest call volume of any specialist), never gates Committee approval — smallest blast radius of any misjudgment. |
| `software-engineer` | standard | Highest-volume implementer; its output *is* the delivered code — the one role where "cheaper but shallower" risk is least acceptable to trade for savings. |
| `code-reviewer` | standard | General-purpose review rigor, broader scope than `qa-engineer`'s bounded testing lens. |
| `database-engineer` | standard | Schema/query mistakes are comparatively costly and sometimes hard to reverse once deployed. |
| `debug-performance-engineer` | standard | Root-cause analysis benefits from stronger reasoning than a bounded checklist task. |
| `devops-engineer` | standard | Pipeline/deploy judgment — real risk, though usually caught by existing gates before reaching production. |
| `integration-engineer` | standard | Failure-mode/contract reasoning across systems — not a bounded task. |
| `refactoring-engineer` | standard | Behavior-preservation judgment — the whole job is *not* missing a subtle side effect. |

`documentation-architect` and `technical-mentor` in `economy` were this ADR's own extension beyond
the user's two named examples — flagged explicitly for review rather than folded in silently, and
approved as proposed.

## Consequences

- Additive: one new column + migration (`d7217ce7bdf2`, `server_default='standard'` backfills
  every existing row), one new config file + loader, one `container.py` accessor, one new
  resolution function in `specialist_runner.py`, 14 one-line frontmatter additions.
- New tests: `tests/unit/test_model_tier_loader.py`, `tests/unit/test_config_loader.py`, 4 new
  cases in `tests/integration/test_specialist_runner.py` (standard = no-op, economy resolves via
  the real shipped `model_tiers.yaml`, `model_override` wins over tier, unknown tier degrades
  safely). Full suite: 105 passed, 3 skipped (same pre-existing Neo4j pair).
- `scripts/seed_project.py default` re-run after applying Decision 4: all 14 specialists persisted
  with their approved tier (`chief-architect`/`security-engineer`/`compliance-engineer` →
  `premium`; `support-triage`/`qa-engineer`/`documentation-architect`/`technical-mentor` →
  `economy`; the remaining 7 → `standard`), verified by direct query against the real local
  database — confirms the migration + parser + upsert path round-trips cleanly end to end, not
  just against the throwaway test DB.
- Real effect starting now: any `code_change` demand routes `chief-architect`/`security-engineer`/
  `compliance-engineer` calls to Opus and `support-triage`/`qa-engineer`/`documentation-architect`/
  `technical-mentor` calls to Haiku (Anthropic) — the first Etapa in this sequence to actually
  change which model answers a call, not just observe or discount it.

## Explicitly out of scope (belongs to a later Etapa, or was rejected)

- **Per-specialist provider override** (not just tier/model) — ADR-0008 already rejected a
  per-specialist `AIProviderRegistry` for lack of a real use case; this Etapa doesn't reopen that.
- **Selective Committee triage, Batch API** (Etapas D/E) — unstarted.

## Follow-up (2026-08-22) — placeholder prices replaced with verified values

Placeholders in `model_pricing.yaml` and `model_tiers.yaml`'s OpenAI row (both flagged in their
own header comments since ADR-0017/this ADR's first pass) replaced by values the user verified
directly against each provider's official pricing page on 2026-08-22 — see the comment block at
the top of `model_pricing.yaml` for the two source URLs and the expiration date of `gpt-5.6-sol`'s
promotional rate (2026-11-21).

Two things came up while applying this that are worth recording:
- **Schema didn't fit the source data 1:1.** The verified data had per-model dimensions this
  codebase's `ModelPricing` (`domain/cost.py`) doesn't model: Anthropic's separate 5-minute vs
  1-hour cache-write price (collapsed to the 5-minute rate — the one `anthropic_provider.py`
  actually uses, ADR-0018), and both providers' batch-API and OpenAI's long-context pricing tiers
  (recorded as comments next to each entry, not silently dropped, but not wired into any
  calculation — Etapa E is the module that would consume batch pricing, not built yet).
- **The source data's "standard" tier mapping was NOT added as an active `model_tiers.yaml`
  entry**, on purpose: this ADR's Decision 2 makes `model_tier="standard"` short-circuit to "no
  override" in code before the tier table is ever consulted, specifically so `ANTHROPIC_MODEL`/
  `OPENAI_MODEL` stay the single source of truth for it. Adding a "standard" row would have been
  dead data that contradicts the file's own stated design in its header comment. The verified
  numbers are recorded as comments instead, alongside a real finding: `anthropic standard =
  claude-sonnet-5` already matches `.env`'s `ANTHROPIC_MODEL`, but `openai standard =
  gpt-5.6-terra` does **not** match the current `OPENAI_MODEL` default (`gpt-4o`) — updating that
  default was out of this task's scope and was left untouched, flagged here instead of acted on.
- **Opus identifier confirmed, no mismatch.** `container.py` has no hardcoded Opus reference
  anywhere — `model_tiers.yaml` itself is the only source of the string sent to the API for
  `premium`, and it already said `claude-opus-5` before this pass. `claude-opus-4-8` (identical
  pricing) was added to `model_pricing.yaml` for completeness but isn't referenced by any tier.

Suite re-run after the swap: 105 passed, 3 skipped — unchanged, since no existing test hardcodes
the real shipped file's exact model names/numbers (they use their own local fixtures or temp
files; see `tests/unit/test_pricing_loader.py`/`test_model_tier_loader.py`).
