"""Composition root: the one place that instantiates concrete infrastructure classes and wires
them to the Protocols application/ depends on. Interface routes and scripts import from here,
never from infrastructure/ directly.
"""

from __future__ import annotations

from functools import lru_cache

from psycortex.config import get_settings
from psycortex.domain.cost import ModelPricing
from psycortex.domain.ports import (
    AIProvider,
    AzureDevOpsClient,
    ContextEngine,
    DocgenPort,
    GraphMemoryPort,
    RepositoryProvider,
    RepositorySource,
)
from psycortex.infrastructure.context.filesystem_context_engine import FilesystemContextEngine
from psycortex.infrastructure.db.repository_provider import SqlRepositoryProvider
from psycortex.infrastructure.docgen.engine import DocgenEngine
from psycortex.infrastructure.graph.graphiti_adapter import GraphitiMemoryAdapter
from psycortex.infrastructure.llm.anthropic_provider import AnthropicProvider
from psycortex.infrastructure.llm.claude_bridge_provider import ClaudeBridgeProvider
from psycortex.infrastructure.llm.openai_provider import OpenAIProvider
from psycortex.infrastructure.llm.model_tier_loader import load_model_tiers
from psycortex.infrastructure.llm.pricing_loader import load_model_pricing
from psycortex.infrastructure.vcs.azure_devops_client import AzureDevOpsRestClient
from psycortex.infrastructure.vcs.git_repository_source import GitBackedRepositorySource


@lru_cache
def get_ai_provider() -> AIProvider:
    """PLANO-DIFSEC E7: every provider comes masked (infrastructure/llm/masking_provider.py) —
    secrets, connection-string credentials and KYC personal data never reach a model."""
    from psycortex.infrastructure.llm.masking_provider import masked

    settings = get_settings()
    if settings.ai_provider == "openai":
        return masked(OpenAIProvider(api_key=settings.openai_api_key, default_model=settings.openai_model))
    if settings.ai_provider == "claude_bridge":
        return masked(ClaudeBridgeProvider(settings.claude_bridge_url, settings.claude_bridge_timeout_seconds))
    return masked(AnthropicProvider(api_key=settings.anthropic_api_key, default_model=settings.anthropic_model))


@lru_cache
def get_docgen_engine() -> DocgenPort:
    return DocgenEngine(projects_root=get_settings().projects_root)


@lru_cache
def get_context_engine() -> ContextEngine:
    return FilesystemContextEngine()


def get_repository_provider() -> RepositoryProvider:
    """ADR-0006 (Fases 3-8): deliberately NOT @lru_cache, unlike every other get_* here — a
    RepositoryProvider is one-per-unit-of-work (it opens a fresh Session on __enter__), not a
    process-lifetime singleton, the same reason a raw Session could never be cached either."""
    return SqlRepositoryProvider()


@lru_cache
def get_repository_source() -> RepositorySource:
    settings = get_settings()
    return GitBackedRepositorySource(
        cache_dir=settings.repo_cache_dir,
        github_token=settings.github_token,
        azure_devops_pat=settings.azure_devops_pat,
    )


@lru_cache
def get_azure_devops_client() -> AzureDevOpsClient:
    return AzureDevOpsRestClient(pat=get_settings().azure_devops_pat)


@lru_cache
def get_model_pricing() -> dict[tuple[str, str], ModelPricing]:
    """AI cost-orchestration (ADR-0017): the configurable price table, loaded once from
    infrastructure/llm/model_pricing.yaml — not a Protocol-backed port, since it's plain
    read-only config data, not an external system with multiple possible implementations."""
    return load_model_pricing()


@lru_cache
def get_model_tier_table() -> dict[tuple[str, str], str]:
    """AI cost-orchestration Etapa C (ADR-0019): (provider, tier) -> concrete model, loaded once
    from infrastructure/llm/model_tiers.yaml. Same "plain config, not a port" rationale as
    get_model_pricing (ADR-0017 Decision 3) — no swappable-implementation story exists for this
    data."""
    return load_model_tiers()


@lru_cache
def get_graph_memory() -> GraphMemoryPort:
    settings = get_settings()
    return GraphitiMemoryAdapter(
        neo4j_uri=settings.neo4j_uri,
        neo4j_user=settings.neo4j_user,
        neo4j_password=settings.neo4j_password,
        anthropic_api_key=settings.anthropic_api_key,
        openai_api_key=settings.openai_api_key,
        neo4j_database=settings.neo4j_database,
    )
