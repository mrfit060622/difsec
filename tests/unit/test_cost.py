"""AI cost-orchestration (ADR-0017): pure arithmetic over domain/cost.py — no DB, no provider,
no container involved."""

from __future__ import annotations

from psycortex.domain.cost import ModelPricing, estimate_cost_usd, had_cache_hit

_PRICING = ModelPricing(
    provider="anthropic",
    model="claude-sonnet-5",
    input_price_per_million_tokens=3.0,
    output_price_per_million_tokens=15.0,
    cache_write_price_per_million_tokens=3.75,
    cache_read_price_per_million_tokens=0.30,
)


def test_estimate_cost_usd_combines_input_and_output_tokens():
    usage = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}
    assert estimate_cost_usd(usage, _PRICING) == 18.0  # 3.0 + 15.0


def test_estimate_cost_usd_includes_cache_write_and_read_tokens():
    usage = {"input_tokens": 0, "output_tokens": 0, "cache_write_tokens": 1_000_000, "cache_read_tokens": 1_000_000}
    assert estimate_cost_usd(usage, _PRICING) == 4.05  # 3.75 + 0.30


def test_estimate_cost_usd_missing_usage_keys_treated_as_zero_not_an_error():
    assert estimate_cost_usd({}, _PRICING) == 0.0


def test_estimate_cost_usd_returns_none_when_no_pricing_configured():
    assert estimate_cost_usd({"input_tokens": 100, "output_tokens": 50}, None) is None


def test_had_cache_hit_true_only_when_cache_read_tokens_positive():
    assert had_cache_hit({"cache_read_tokens": 5}) is True
    assert had_cache_hit({"cache_read_tokens": 0}) is False
    assert had_cache_hit({}) is False


# AI cost-orchestration Etapa E (ADR-0021): batch pricing.
_PRICING_WITH_BATCH = ModelPricing(
    provider="anthropic",
    model="claude-sonnet-5",
    input_price_per_million_tokens=3.0,
    output_price_per_million_tokens=15.0,
    batch_input_price_per_million_tokens=1.5,
    batch_output_price_per_million_tokens=7.5,
)


def test_estimate_cost_usd_via_batch_uses_batch_rates_not_synchronous_ones():
    usage = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}
    assert estimate_cost_usd(usage, _PRICING_WITH_BATCH, via_batch=True) == 9.0  # 1.5 + 7.5, not 3.0 + 15.0


def test_estimate_cost_usd_via_batch_false_still_uses_synchronous_rates():
    usage = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}
    assert estimate_cost_usd(usage, _PRICING_WITH_BATCH, via_batch=False) == 18.0


def test_estimate_cost_usd_via_batch_returns_none_when_no_batch_price_configured():
    """_PRICING (module-level) has no batch_input/output price at all — must never fall back to
    the synchronous rate, since that would misreport what batch actually costs."""
    usage = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}
    assert estimate_cost_usd(usage, _PRICING, via_batch=True) is None
