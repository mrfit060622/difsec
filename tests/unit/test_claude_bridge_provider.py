"""ADR-0027: ClaudeBridgeProvider talks HTTP to the local claude_sdk/ bridge. Mocks httpx.post (the
provider's only external call) and checks the CompletionResult shape and the estimated cost.
"""

from __future__ import annotations

import pytest

import psycortex.infrastructure.llm.claude_bridge_provider as bridge_module
from psycortex.domain.cost import estimate_cost_usd
from psycortex.domain.ports import CompletionRequest
from psycortex.infrastructure.llm.claude_bridge_provider import ClaudeBridgeProvider
from psycortex.infrastructure.llm.pricing_loader import load_model_pricing


class _FakeResponse:
    def __init__(self, body: dict):
        self._body = body

    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict:
        return self._body


def _patch_post(monkeypatch, body: dict) -> list[dict]:
    calls: list[dict] = []

    def fake_post(url, json, timeout):
        calls.append({"url": url, "json": json, "timeout": timeout})
        return _FakeResponse(body)

    monkeypatch.setattr(bridge_module.httpx, "post", fake_post)
    return calls


def test_complete_maps_bridge_response_to_completion_result(monkeypatch):
    calls = _patch_post(
        monkeypatch,
        {
            "response": "OK",
            "model": "claude-sonnet-5",
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 2, "output_tokens": 4, "cache_creation_input_tokens": 1383, "cache_read_input_tokens": 2626},
        },
    )
    provider = ClaudeBridgeProvider("http://127.0.0.1:8765/", 30)

    result = provider.complete(CompletionRequest(system_prompt="sys", user_message="hi"))

    assert calls[0] == {"url": "http://127.0.0.1:8765/chat", "json": {"prompt": "hi", "system": "sys"}, "timeout": 30}
    assert result.text == "OK"
    assert result.provider == "claude_bridge"
    assert result.model == "claude-sonnet-5"
    assert result.usage == {"input_tokens": 2, "output_tokens": 4, "cache_write_tokens": 1383, "cache_read_tokens": 2626}


def test_complete_without_usage_keeps_usage_none_instead_of_fabricating_zero(monkeypatch):
    _patch_post(monkeypatch, {"response": "OK", "model": "claude-sonnet-5"})

    result = ClaudeBridgeProvider("http://x", 30).complete(CompletionRequest(system_prompt="sys", user_message="hi"))

    assert result.usage is None


def test_complete_raises_when_bridge_reports_error(monkeypatch):
    _patch_post(monkeypatch, {"error": "RuntimeError", "message": "boom"})

    with pytest.raises(RuntimeError, match="boom"):
        ClaudeBridgeProvider("http://x", 30).complete(CompletionRequest(system_prompt="sys", user_message="hi"))


def test_estimated_cost_reuses_anthropic_prices_for_claude_bridge():
    table = load_model_pricing()
    usage = {"input_tokens": 1_000_000, "output_tokens": 1_000_000, "cache_write_tokens": 0, "cache_read_tokens": 0}

    assert estimate_cost_usd(usage, table[("claude_bridge", "claude-sonnet-5")]) == estimate_cost_usd(usage, table[("anthropic", "claude-sonnet-5")])
    assert estimate_cost_usd(usage, table[("claude_bridge", "claude-sonnet-5")]) is not None
