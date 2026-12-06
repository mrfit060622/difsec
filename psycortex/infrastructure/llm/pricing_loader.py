"""Loads the configurable model-pricing table (AI cost-orchestration, ADR-0017) from
model_pricing.yaml — a plain data file, not Python, so prices can be corrected without a
redeploy. A missing file or a missing provider/model entry both degrade to "no price known" at
lookup time (the caller gets no dict key), never a fabricated $0 — domain.cost.estimate_cost_usd
already treats a missing ModelPricing as None, not zero.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import yaml

from psycortex.domain.cost import ModelPricing

_DEFAULT_PATH = Path(__file__).parent / "model_pricing.yaml"


def load_model_pricing(path: Path | None = None) -> dict[tuple[str, str], ModelPricing]:
    """Keyed by (provider, model) — the same pair every SpecialistExecution row now records via
    provider_used/model_used, so lookup is a direct dict hit with no fuzzy matching.
    """
    target = path or _DEFAULT_PATH
    if not target.exists():
        return {}
    data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    table = {
        (entry["provider"], entry["model"]): ModelPricing(
            provider=entry["provider"],
            model=entry["model"],
            input_price_per_million_tokens=entry["input_price_per_million_tokens"],
            output_price_per_million_tokens=entry["output_price_per_million_tokens"],
            cache_write_price_per_million_tokens=entry.get("cache_write_price_per_million_tokens", 0.0),
            cache_read_price_per_million_tokens=entry.get("cache_read_price_per_million_tokens", 0.0),
            # AI cost-orchestration Etapa E (ADR-0021): None (not 0.0) when absent — see
            # ModelPricing's own docstring on why batch fields default differently than cache fields.
            batch_input_price_per_million_tokens=entry.get("batch_input_price_per_million_tokens"),
            batch_output_price_per_million_tokens=entry.get("batch_output_price_per_million_tokens"),
        )
        for entry in data.get("models", [])
    }
    # ADR-0027: claude_bridge answers with the same Claude models — estimated ("API-equivalent")
    # cost reuses the anthropic prices, so there's one place to correct them.
    table.update({("claude_bridge", model): replace(p, provider="claude_bridge") for (provider, model), p in list(table.items()) if provider == "anthropic"})
    return table
