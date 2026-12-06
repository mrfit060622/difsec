"""AI cost-orchestration (ADR-0017): pure cost-estimation logic over already-persisted token
usage — zero framework imports, same constraint domain/ports.py holds itself to. Pricing data is
never hardcoded here: it is configuration (infrastructure/llm/model_pricing.yaml), because
provider prices change independently of this code and a redeploy shouldn't be required to correct
a number.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelPricing:
    provider: str
    model: str
    input_price_per_million_tokens: float
    output_price_per_million_tokens: float
    # Anthropic prices cache writes above the base input rate and cache reads well below it;
    # OpenAI's automatic caching has no separate write step (0.0 default covers that case too).
    cache_write_price_per_million_tokens: float = 0.0
    cache_read_price_per_million_tokens: float = 0.0
    # AI cost-orchestration Etapa E (ADR-0021): batch-API input/output rates (typically ~50% off
    # the synchronous rate). Unlike the cache fields above, these default to None, not 0.0 — a
    # model with no configured batch price must never be estimated as free-via-batch; see
    # estimate_cost_usd's via_batch branch.
    batch_input_price_per_million_tokens: float | None = None
    batch_output_price_per_million_tokens: float | None = None


def estimate_cost_usd(usage: dict[str, int], pricing: ModelPricing | None, *, via_batch: bool = False) -> float | None:
    """None means "no price configured for this provider/model" (or, when `via_batch=True`, no
    batch price configured even if the synchronous price is known) — never coerced to 0.0, which
    would be indistinguishable from a call that really did cost nothing. Same "never silently
    default enrichment data" contract SpecialistExecution.confidence already follows.

    `via_batch` swaps only the input/output rate — cache pricing isn't modeled for batch requests
    (Anthropic's Batch API has its own, separate interaction with prompt caching that this
    codebase doesn't send batch requests through yet; a known simplification, see ADR-0021).
    """
    if pricing is None:
        return None
    input_tokens = usage.get("input_tokens", 0)
    output_tokens = usage.get("output_tokens", 0)
    cache_write_tokens = usage.get("cache_write_tokens", 0)
    cache_read_tokens = usage.get("cache_read_tokens", 0)

    if via_batch:
        if pricing.batch_input_price_per_million_tokens is None or pricing.batch_output_price_per_million_tokens is None:
            return None
        input_price = pricing.batch_input_price_per_million_tokens
        output_price = pricing.batch_output_price_per_million_tokens
    else:
        input_price = pricing.input_price_per_million_tokens
        output_price = pricing.output_price_per_million_tokens

    total = (
        input_tokens * input_price
        + output_tokens * output_price
        + cache_write_tokens * pricing.cache_write_price_per_million_tokens
        + cache_read_tokens * pricing.cache_read_price_per_million_tokens
    )
    return total / 1_000_000


def had_cache_hit(usage: dict[str, int]) -> bool:
    return usage.get("cache_read_tokens", 0) > 0
