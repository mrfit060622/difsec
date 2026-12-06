"""Loads the configurable model-tier routing table (AI cost-orchestration Etapa C, ADR-0019) from
model_tiers.yaml — plain data, not Python, so a provider's new economy/premium model can be wired
in without a code change or redeploy. A missing file, or a (provider, tier) pair with no entry,
both degrade to "no override" at lookup time (the caller gets no dict key) — never a fabricated
model name; the caller (application/specialist_runner.py) already treats that the same as
model_tier="standard": the provider's own configured default_model applies.
"""

from __future__ import annotations

from pathlib import Path

import yaml

_DEFAULT_PATH = Path(__file__).parent / "model_tiers.yaml"


def load_model_tiers(path: Path | None = None) -> dict[tuple[str, str], str]:
    """Keyed by (provider, tier) -> concrete model name."""
    target = path or _DEFAULT_PATH
    if not target.exists():
        return {}
    data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    return {(entry["provider"], entry["tier"]): entry["model"] for entry in data.get("tiers", [])}
