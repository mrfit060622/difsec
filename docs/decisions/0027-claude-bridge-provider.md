---
titulo: "ClaudeBridgeProvider: Claude via Claude Agent SDK (claude_sdk/ bridge) as a third AIProvider"
status: Implemented
date: 2026-09-19
---

# ADR-0027 — ClaudeBridgeProvider: Claude via the Local `claude_sdk/` Bridge

**Scope:** PsyCortex (`infrastructure/llm/`, `config.py`, `container.py`, `claude_sdk/`)
**Status:** Implemented (2026-09-19)
**Date:** 2026-09-19

## Context

`claude_sdk/` is a local HTTP bridge (Starlette, `127.0.0.1:8765`) that answers prompts through the
Claude Agent SDK, i.e. the logged-in Claude Code session, so consumption comes out of the account's
plan quota instead of a paid `ANTHROPIC_API_KEY`. The platform already selects its LLM through
`AIProvider` (ADR-0012), so the bridge fits as one more implementation, with no change to
`application/`.

## Decision 1 — Third provider, same platform-wide selection

`infrastructure/llm/claude_bridge_provider.py` implements `AIProvider.complete()` over `httpx`
(never imports the SDK, which lives in the bridge's own venv). Selected by `AI_PROVIDER=claude_bridge`
(`Settings.ai_provider`, ADR-0012 Decision 2 unchanged — still platform-wide, not per-specialist).
New settings: `claude_bridge_url`, `claude_bridge_timeout_seconds`.

## Decision 2 — Bridge returns `model` and `usage`; accepts `system`

`POST /chat` keeps `{"prompt"}` working and additionally accepts `system`, returning `response`,
`model`, `usage` (from `ResultMessage.usage`) and `stop_reason`. `usage` is mapped to the same four
keys every provider reports (`input_tokens`, `output_tokens`, `cache_write_tokens`,
`cache_read_tokens`). A missing `usage` stays `None`, never a fabricated zero.

## Decision 3 — Estimated cost kept, reported as its own provider

Results carry `provider="claude_bridge"`, so the metrics dashboard separates the API-equivalent
estimate from real API spend. `pricing_loader.load_model_pricing()` copies every `anthropic` entry as
`claude_bridge`, so prices live in one place (`model_pricing.yaml`). The number is an *estimate of
what the same tokens would cost on the API*, not a charge: the real consumption is plan quota.

## Decision 4 — PsyCortex starts the bridge itself

`bridge_launcher.start_bridge_if_needed()` runs in `main._lifespan` when `AI_PROVIDER=claude_bridge`: if `/health` already answers the bridge is reused (and left alone on shutdown); otherwise it spawns `claude_sdk/.venv/Scripts/python.exe claude_bridge.py` (`claude_bridge_dir`, default `./claude_sdk`) and terminates it on shutdown. Non-local URLs are never started. Failure to start is logged, never fatal. Covers `uvicorn` and the Windows Service alike; a hard kill of the app skips shutdown and can leave the bridge running, which the next startup then reuses. Under the Windows Service, the service account must be the one logged into Claude Code.

## Consequences

- No model routing: `model_override` and economy/premium tiers (ADR-0019) are not forwarded and
  `model_tiers.yaml` has no `claude_bridge` entries. The bridge answers with Claude Code's default
  model (decision of the maintainer: terminal usage with that model has been sufficient).
- `max_tokens` and `cacheable_system_prefix` (ADR-0018) are not forwarded either.
- No `BatchAIProvider`: the Auditor already falls back to synchronous execution (ADR-0021).
- Estimate is approximate: Claude Code adds its own context overhead (~4k cached tokens observed on a
  trivial call), and its cache writes use the 1-hour tier while `model_pricing.yaml` prices the
  5-minute rate.
- The bridge must be running (`claude_sdk/iniciar.ps1`); if not, `complete()` fails with an
  `httpx` connection error.
- Real end-to-end verified only against the bridge (live call returned model `claude-sonnet-5` and
  usage); a full pipeline run with `AI_PROVIDER=claude_bridge` was not exercised.

## Explicitly rejected alternatives

- **Reporting `provider="anthropic"`.** Rejected — would merge subscription-equivalent estimates with
  real API spend in the metrics dashboard.
- **Using the CLI's `total_cost_usd`.** Rejected — a second, unversioned pricing source that
  wouldn't be comparable with the other providers' estimates.
