"""AI cost-orchestration Etapa C (ADR-0019): infrastructure/llm/model_tier_loader.py reads the
configurable model_tiers.yaml — tested against a throwaway temp file, never the real one, so a
future tier edit in the shipped file can never make this test brittle."""

from __future__ import annotations

from pathlib import Path

from psycortex.infrastructure.llm.model_tier_loader import load_model_tiers

_YAML = """
tiers:
  - provider: anthropic
    tier: economy
    model: claude-haiku-4-5
  - provider: anthropic
    tier: premium
    model: claude-opus-5
"""


def test_load_model_tiers_parses_entries_keyed_by_provider_and_tier(tmp_path: Path):
    path = tmp_path / "model_tiers.yaml"
    path.write_text(_YAML, encoding="utf-8")

    table = load_model_tiers(path)

    assert table == {
        ("anthropic", "economy"): "claude-haiku-4-5",
        ("anthropic", "premium"): "claude-opus-5",
    }


def test_load_model_tiers_missing_file_returns_empty_table(tmp_path: Path):
    assert load_model_tiers(tmp_path / "does-not-exist.yaml") == {}


def test_load_model_tiers_default_path_loads_the_shipped_file_and_never_defines_standard():
    """"standard" must never appear in this file — see model_tiers.yaml's own header comment and
    application/specialist_runner.py._resolve_model_override."""
    table = load_model_tiers()
    tiers = {tier for _, tier in table}
    assert "standard" not in tiers
