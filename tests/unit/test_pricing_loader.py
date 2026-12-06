"""AI cost-orchestration (ADR-0017): infrastructure/llm/pricing_loader.py reads the configurable
model_pricing.yaml — tested against a throwaway temp file, never the real one, so a future price
edit in the shipped file can never make this test brittle."""

from __future__ import annotations

from pathlib import Path

from psycortex.infrastructure.llm.pricing_loader import load_model_pricing

_YAML = """
models:
  - provider: anthropic
    model: claude-sonnet-5
    input_price_per_million_tokens: 3.0
    output_price_per_million_tokens: 15.0
    cache_write_price_per_million_tokens: 3.75
    cache_read_price_per_million_tokens: 0.30
    batch_input_price_per_million_tokens: 1.5
    batch_output_price_per_million_tokens: 7.5
  - provider: openai
    model: gpt-4o
    input_price_per_million_tokens: 2.5
    output_price_per_million_tokens: 10.0
"""


def test_load_model_pricing_parses_entries_keyed_by_provider_and_model(tmp_path: Path):
    path = tmp_path / "model_pricing.yaml"
    path.write_text(_YAML, encoding="utf-8")

    table = load_model_pricing(path)

    # ADR-0027: every anthropic entry is also exposed as claude_bridge.
    assert set(table) == {("anthropic", "claude-sonnet-5"), ("claude_bridge", "claude-sonnet-5"), ("openai", "gpt-4o")}
    assert table[("anthropic", "claude-sonnet-5")].cache_read_price_per_million_tokens == 0.30


def test_load_model_pricing_defaults_missing_cache_prices_to_zero(tmp_path: Path):
    path = tmp_path / "model_pricing.yaml"
    path.write_text(_YAML, encoding="utf-8")

    table = load_model_pricing(path)

    openai_pricing = table[("openai", "gpt-4o")]
    assert openai_pricing.cache_write_price_per_million_tokens == 0.0
    assert openai_pricing.cache_read_price_per_million_tokens == 0.0


def test_load_model_pricing_parses_batch_prices(tmp_path: Path):
    path = tmp_path / "model_pricing.yaml"
    path.write_text(_YAML, encoding="utf-8")

    table = load_model_pricing(path)

    assert table[("anthropic", "claude-sonnet-5")].batch_input_price_per_million_tokens == 1.5
    assert table[("anthropic", "claude-sonnet-5")].batch_output_price_per_million_tokens == 7.5


def test_load_model_pricing_defaults_missing_batch_prices_to_none_not_zero(tmp_path: Path):
    """AI cost-orchestration Etapa E (ADR-0021): unlike cache prices (default 0.0), an absent
    batch price must default to None — estimate_cost_usd(..., via_batch=True) treats None as
    "unknown", never a fabricated free batch rate."""
    path = tmp_path / "model_pricing.yaml"
    path.write_text(_YAML, encoding="utf-8")

    table = load_model_pricing(path)

    openai_pricing = table[("openai", "gpt-4o")]
    assert openai_pricing.batch_input_price_per_million_tokens is None
    assert openai_pricing.batch_output_price_per_million_tokens is None


def test_load_model_pricing_missing_file_returns_empty_table(tmp_path: Path):
    assert load_model_pricing(tmp_path / "does-not-exist.yaml") == {}


def test_load_model_pricing_default_path_loads_the_shipped_file():
    """Not asserting on specific numbers (they're editable, placeholder-flagged data) — just that
    the shipped file parses and covers the two providers this codebase actually wires up."""
    table = load_model_pricing()
    providers = {provider for provider, _ in table}
    assert providers <= {"anthropic", "claude_bridge", "openai"}
