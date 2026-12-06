---
titulo: "Multi Providers (Módulo 12): OpenAIProvider as the second AIProvider implementation, platform-wide selection"
status: Implemented
date: 2026-08-09
---

# ADR-0012 — Multi Providers: Second AIProvider Implementation, Platform-Wide Selection

**Scope:** PsyCortex (Módulo 12; touches `infrastructure/llm/`, `config.py`, `container.py`, `pyproject.toml`)
**Status:** Implemented (2026-08-09)
**Date:** 2026-08-09

## Context

`domain/ports.py:AIProvider` had exactly one real implementation (`AnthropicProvider`) since the
MVP build. An abstraction proven by a single implementer doesn't prove much about itself — this
module's own stated goal is a second real implementation to confirm nothing in `application/`
secretly depends on Anthropic-specific response shapes.

## Decision 1 — `OpenAIProvider`, same shape as `AnthropicProvider`

`infrastructure/llm/openai_provider.py` is the only file allowed to import the `openai` SDK, same
rule `anthropic_provider.py` already follows for `anthropic` — a concrete `AIProvider` that
constructs the SDK client in `__init__` and translates `CompletionRequest`/`CompletionResult` at
the boundary, using the Chat Completions API (`chat.completions.create`) with a plain
system+user message pair — no streaming, no tools, nothing beyond what the two dataclasses
already model.

## Decision 2 — Provider selection is platform-wide, not per-specialist

A single `Settings.ai_provider: str = "anthropic"` env var, read once by
`container.get_ai_provider()` (still `@lru_cache`d — the choice is fixed per process, same as
before). **Not reopened for this module**: ADR-0008 (2026-08-04) already rejected a
per-specialist `AIProviderRegistry` in this codebase as speculative abstraction — zero confirmed
use case, only a hypothetical one ("a cheaper specialist on OpenAI, a stricter one on
Anthropic"). Building the second provider now doesn't by itself create that confirmed use case;
`docs/ROADMAP.md`'s own original design note for this module already recommended starting
platform-wide and only evolving to per-specialist "se houver caso de uso real" — this decision
follows that recommendation rather than re-deriving it, and should not be reopened without a
concrete, non-hypothetical need.

## Decision 3 — Parity test mocks each real SDK client, not two hand-written fakes

`tests/unit/test_ai_providers.py` (new — no unit test existed for `AnthropicProvider` in
isolation before this). Comparing two hand-written fakes against each other would prove little
(two stubs always "match" if written to match); instead each test monkeypatches the provider
module's own SDK client class (`anthropic.Anthropic` / `openai.OpenAI`) with a fake shaped like
that SDK's real response, then exercises the real `AnthropicProvider.complete`/
`OpenAIProvider.complete` and asserts both produce a `CompletionResult` with identical field
shape (types, `usage` keys) and correctly honor `model_override` — proving the two real adapters
agree at the boundary that already matters (`execute_and_persist`), not just that their declared
types match.

## Consequences

- Additive only: new file, two new `Settings` fields (`ai_provider`, `openai_model`;
  `openai_api_key` already existed for Graphiti's embeddings and is reused, not duplicated), one
  branch in `container.get_ai_provider()`. Default (`AI_PROVIDER=anthropic`, unset) preserves
  exactly today's behavior.
- `openai` moves from a transitive dependency (via `graphiti-core[openai]`) to a direct one in
  `pyproject.toml`, since `openai_provider.py` now imports it directly.
- Real end-to-end verification (`AI_PROVIDER=openai` against a live OpenAI account) is unverified
  in this session — no `OPENAI_API_KEY` was available; verified structurally instead (the
  container selects the correct class; construction fails only on missing credentials, the
  expected failure mode). Same caveat pattern as every other module's "no real API key this
  session" note.

## Explicitly rejected alternatives

- **Per-specialist `provider_override`/`AIProviderRegistry`.** Rejected — see Decision 2; already
  rejected once in ADR-0008 for lack of a confirmed use case, and this module doesn't introduce
  one on its own.
- **Streaming/tool-use support in either provider.** Out of scope — `CompletionRequest`/
  `CompletionResult` don't model either today, and nothing in `application/` needs them; adding
  either speculatively would repeat the mistake ADR-0008 already caught once.
