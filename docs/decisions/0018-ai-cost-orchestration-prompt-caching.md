---
titulo: "AI cost-orchestration, Etapa B — prompt caching"
status: Implemented
date: 2026-08-22
---

# ADR-0018 — AI Cost Orchestration, Etapa B: Prompt Caching

**Scope:** PsyCortex (`domain/ports.py:CompletionRequest.cacheable_system_prefix`,
`infrastructure/llm/prompt_builder.py`, `infrastructure/llm/anthropic_provider.py`,
`application/specialist_runner.py`, `application/committee_service.py`)
**Status:** Implemented (2026-08-22)
**Date:** 2026-08-22

## Context

Etapa A (ADR-0017) made per-call cost/token/cache observable but changed nothing about what's
actually sent to a provider. Etapa B is the first real lever: mark the part of each prompt that's
genuinely reused across calls so a provider's own caching mechanism can discount it, without
touching what varies per call (the demand itself).

## Decision 1 — `CompletionRequest` carries an optional literal prefix, not a structured prompt type

`cacheable_system_prefix: str | None` was added to `CompletionRequest` rather than restructuring
`system_prompt` into a list of typed segments. It must be a literal prefix of `system_prompt` —
the provider adapter is responsible for the split; `prompt_builder.py` is responsible for the
prefix actually being one (proven by `tests/unit/test_prompt_builder.py`, not just asserted in a
docstring). This keeps `CompletionRequest` provider-agnostic and keeps every existing caller that
doesn't pass the field working exactly as before (`None` default): the Auditor and Mentor prompts
(`build_audit_prompt`/`build_mentor_prompt`) are deliberately untouched by this Etapa — audit
prompts vary per repository scan and mentor prompts run once per demand, neither has the same
"same specialist, many calls, identical prefix" shape that makes caching worth the complexity here,
and generalizing without a second concrete need would repeat the mistake ADR-0008 already rejected
once.

## Decision 2 — What's cacheable, per prompt

- **`build_specialist_prompt`** (specialist_execution stage): cacheable = specialist persona (role
  + `system_prompt_body` from the project's `.md` file) + the Context Engine's project-context
  summary (fixed for the whole Committee round) + the fixed JSON response schema. Not cacheable:
  `playbook_guidance` (varies by `demand_type`) and the demand text itself (`user_message`,
  unchanged — never touched by caching). This required reordering the assembled string so the
  cacheable content is a contiguous prefix — `playbook_guidance` moved from right after the persona
  to the very end, immediately before the model produces its answer. A deliberate, visible
  behavior change to every specialist call's prompt layout, not a silent one; the e2e test
  (`test_example_demand_flow.py`) still passes unmodified, since it only asserts on parsed JSON
  output, not exact prompt text.
- **`build_committee_prompt`** (Committee verdict stage): the *entire* system prompt is now
  cacheable. `change_types` used to be embedded in the system prompt (varies per demand) — moved
  into `user_message` specifically so the committee system prompt for a given specialist becomes
  byte-identical across every demand it ever reviews, not just within one round. This is a bigger
  win than the roadmap's literal "per Committee round" framing: caching now survives *across*
  rounds and demands too, as long as Anthropic's ephemeral cache (5-minute TTL) hasn't expired —
  which it usually hasn't, given how close together a Committee's member calls happen.

## Decision 3 — Anthropic gets a real implementation; OpenAI gets an honest "nothing to do"

`anthropic_provider.py`'s new `_build_system_param` sends `system` as a list of two content
blocks (`[cached_prefix, uncached_remainder]`) whenever `cacheable_system_prefix` is set and
actually matches the start of `system_prompt`; falls back to the old plain-string `system` param
otherwise (no cacheable prefix, or a caller bug where it doesn't match — degrades safely, never
raises). No client-side token-count gate was added for Anthropic's ~1024-token minimum cacheable
block size: the API itself simply doesn't cache a too-short block and still returns a valid
response, so a length check here would only add complexity for a case the provider already
handles gracefully.

**OpenAI has no equivalent lever.** Its Chat Completions API caches automatically (repeated exact
prefixes over ~1024 tokens, no `cache_control`-style parameter to opt in a specific segment) — so
`openai_provider.py` needed zero code changes for this Etapa; per the user's own instruction, this
limitation is documented here rather than simulated with a fake per-block marker that would do
nothing on the wire. The prefix-first prompt ordering from Decision 2 still helps OpenAI for free:
its automatic caching benefits from the same "stable content first" shape, just without this
codebase being able to observe or force it explicitly.

## Consequences

- **Validated against the real Anthropic API** (not just fakes) — two live calls sharing a
  ~2,764-token `cacheable_system_prefix`: call 1 returned `cache_write_tokens=2764,
  cache_read_tokens=0`; call 2 (same prefix, different `user_message`) returned
  `cache_write_tokens=0, cache_read_tokens=2764`. Confirms Etapa A's `had_cache_hit()`/cache-hit
  dashboard metric populates correctly from a real cache hit, end to end — not just a shape
  assertion against a mock SDK client.
- Additive to `CompletionRequest`/`execute_and_persist` signatures (new optional
  keyword/parameter, default `None`) — every existing caller (audit_service.py, mentor_service.py,
  every test double across `tests/`) keeps working unchanged.
- New tests: `tests/unit/test_prompt_builder.py` (8 cases — prefix correctness, playbook/demand
  exclusion, cross-demand prefix stability for the Committee prompt) and 3 new cases in
  `tests/unit/test_ai_providers.py` (block-splitting, whole-prompt-cacheable, mismatched-prefix
  fallback). Full suite: 95 passed, 3 skipped (same pre-existing Neo4j pair).
- Real cost impact on future Committee-heavy demands: whichever tokens land in the cached prefix
  bill at Anthropic's cache-write rate once, then cache-read rate (a fraction of base input price)
  on every subsequent reuse within the TTL — `model_pricing.yaml`'s
  `cache_write_price_per_million_tokens`/`cache_read_price_per_million_tokens` columns (added in
  ADR-0017, unused as pure config until now) are what actually prices this in the dashboard.

## Explicitly out of scope (belongs to a later Etapa, or was rejected)

- **Audit/Mentor prompt caching.** Not the shape this Etapa targets (see Decision 1) — a real
  follow-up only with concrete evidence of need, not built speculatively.
- **A client-side minimum-length gate before setting `cache_control`.** Rejected — see Decision 3;
  the provider already degrades gracefully.
- **Simulating cache behavior for OpenAI.** Rejected — see Decision 3; documented as a real
  provider limitation instead.
- **Model-tier routing, selective Committee triage, Batch API** (Etapas C/D/E) — unstarted, depend
  on this Etapa's cache-hit signal to later measure whether they help.
