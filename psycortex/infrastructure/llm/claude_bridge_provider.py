"""AIProvider that reaches Claude through the local `claude_sdk/` bridge (Claude Agent SDK, using
the logged-in Claude Code session) instead of the paid Anthropic API. Talks plain HTTP via httpx —
never imports the SDK itself, which lives in the bridge's own venv. See ADR-0027.
"""

from __future__ import annotations

import httpx

from psycortex.domain.ports import CompletionRequest, CompletionResult


class ClaudeBridgeProvider:
    def __init__(self, base_url: str, timeout_seconds: float):
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds

    def complete(self, request: CompletionRequest) -> CompletionResult:
        # max_tokens, model_override and cacheable_system_prefix are not forwarded: the bridge
        # always answers with Claude Code's own default model and manages its own caching.
        response = httpx.post(
            f"{self._base_url}/chat",
            json={"prompt": request.user_message, "system": request.system_prompt},
            timeout=self._timeout,
        )
        # The bridge answers a failed call with a 500 whose body carries the real reason (e.g.
        # "You've hit your session limit"); raise_for_status alone would reduce it to a bare
        # "500 Internal Server Error" on the demand.
        try:
            data = response.json()
        except ValueError:
            data = {}
        if isinstance(data, dict) and "error" in data:
            raise RuntimeError(f"Claude Bridge: {data.get('message') or data['error']}")
        response.raise_for_status()

        raw_usage = data.get("usage")
        usage = None
        if raw_usage:
            usage = {
                "input_tokens": raw_usage.get("input_tokens", 0),
                "output_tokens": raw_usage.get("output_tokens", 0),
                "cache_write_tokens": raw_usage.get("cache_creation_input_tokens", 0) or 0,
                "cache_read_tokens": raw_usage.get("cache_read_input_tokens", 0) or 0,
            }
        return CompletionResult(
            text=data["response"],
            model=data.get("model") or "unknown",
            stop_reason=data.get("stop_reason"),
            usage=usage,
            raw_response=data,
            provider="claude_bridge",
        )
