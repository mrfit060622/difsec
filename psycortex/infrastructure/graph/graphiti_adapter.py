"""GraphitiMemoryAdapter — the only concrete implementation of domain.ports.GraphMemoryPort.

Wraps a single long-lived `graphiti_core.Graphiti` client (Neo4j-backed, Anthropic for entity/fact
extraction, OpenAI for embeddings — Anthropic has no embeddings API). No other module may import
`graphiti_core` directly; application/ depends only on GraphMemoryPort.

Graphiti's client is async-first (async Neo4j driver, async LLM/embedder calls). The rest of
PsyCortex is 100% synchronous (sync SQLAlchemy sessions, sync FastAPI route handlers) — introducing
a fully async pipeline is out of scope for this change, so each public method here bridges into a
single event loop owned by this adapter for its whole lifetime (see `_run` below). This is safe
today because: FastAPI route handlers in this codebase are `def`, not `async def`, so they already
run on Starlette's threadpool (no event loop to conflict with), and the pipeline never calls the
adapter concurrently from within its own async context (enforced by `_loop_lock`, not just
assumed). If the pipeline ever gains real concurrency or the interface layer moves to `async def`
routes, this bridge needs to be revisited — see
docs/decisions/0005-graphiti-unified-memory-and-knowledge-graph.md.

Earlier revisions of this file used a fresh `asyncio.run()` per call instead of one shared loop.
That looked safe (each call is independent, no `async def` caller in this codebase) but broke the
first time this adapter was actually exercised against a real Neo4j instance with more than one
call in the same test (2026-08-23, against Neo4j AuraDB): Graphiti's async Neo4j driver lazily
binds internal connection-pool state to whichever event loop first touched it, and a second
`asyncio.run()` call — a brand-new loop — then fails with `RuntimeError: ... attached to a
different loop`. `FakeGraphMemory` (used by every other test) has no real event loop at all, so
this was invisible until Neo4j was real. One persistent loop, reused via `run_until_complete`,
keeps the driver's async resources bound to a single loop for the adapter's entire lifetime.
"""

from __future__ import annotations

import asyncio
import threading
from datetime import datetime, timezone

from graphiti_core import Graphiti
from graphiti_core.cross_encoder.openai_reranker_client import OpenAIRerankerClient
from graphiti_core.driver.neo4j_driver import Neo4jDriver
from graphiti_core.embedder.openai import OpenAIEmbedder, OpenAIEmbedderConfig
from graphiti_core.llm_client.anthropic_client import AnthropicClient
from graphiti_core.llm_client.config import LLMConfig
from graphiti_core.nodes import EpisodeType
from graphiti_core.search.search_config import SearchResults
from graphiti_core.search.search_config_recipes import COMBINED_HYBRID_SEARCH_RRF

from psycortex.domain.ports import EpisodeResult, GraphFact


def _group_id(project_id: int) -> str:
    return f"project-{project_id}"


def _facts_from_search_results(results: SearchResults) -> list[GraphFact]:
    node_names: dict[str, str] = {node.uuid: node.name for node in results.nodes}
    facts: list[GraphFact] = []
    for edge in results.edges:
        facts.append(
            GraphFact(
                source_name=node_names.get(edge.source_node_uuid, edge.source_node_uuid),
                target_name=node_names.get(edge.target_node_uuid, edge.target_node_uuid),
                relation=edge.fact,
                valid_at=edge.valid_at,
                invalid_at=edge.invalid_at,
            )
        )
    return facts


class GraphitiMemoryAdapter:
    """Implements GraphMemoryPort. Construct once (see container.get_graph_memory) — building a
    new client per call would be wasteful and Graphiti expects a long-lived instance.
    """

    def __init__(
        self,
        neo4j_uri: str,
        neo4j_user: str,
        neo4j_password: str,
        anthropic_api_key: str,
        openai_api_key: str,
        neo4j_database: str = "neo4j",
    ):
        # Graphiti requires a cross-encoder client at construction time even though the search
        # recipe used here (COMBINED_HYBRID_SEARCH_RRF, see search_facts/get_recent_facts) never
        # invokes it — reuse the same OpenAI key already needed for embeddings rather than adding a
        # new config surface, and pass it explicitly instead of relying on Graphiti's fallback to
        # read OPENAI_API_KEY from the process environment directly.
        self._client = Graphiti(
            # Built explicitly (instead of Graphiti's uri/user/password shortcut) only to pass
            # `database` — that shortcut hardcodes "neo4j", which doesn't exist on AuraDB instances
            # whose database is named after the instance id (see config.neo4j_database).
            graph_driver=Neo4jDriver(neo4j_uri, neo4j_user, neo4j_password, database=neo4j_database),
            # graphiti-core's own default model ('claude-haiku-4-5-latest', unset here would fall
            # back to it) 404s against the real Anthropic API — not a real model alias. Pin to the
            # same identifier the rest of this project already validated for the economy tier (see
            # infrastructure/llm/model_tiers.yaml / model_pricing.yaml), found 2026-08-23 running
            # this adapter against a real Neo4j/Anthropic pair for the first time.
            llm_client=AnthropicClient(config=LLMConfig(api_key=anthropic_api_key, model="claude-haiku-4-5")),
            embedder=OpenAIEmbedder(config=OpenAIEmbedderConfig(api_key=openai_api_key)),
            cross_encoder=OpenAIRerankerClient(config=LLMConfig(api_key=openai_api_key)),
        )
        self._loop = asyncio.new_event_loop()
        # Not reentrant/thread-safe on a shared loop — the class docstring already assumes no
        # concurrent access to one adapter instance; this makes a violation of that assumption
        # fail loudly (a second thread blocks, or a same-thread reentrant call deadlocks) instead
        # of silently corrupting the loop's state.
        self._loop_lock = threading.Lock()

    def _run(self, coro):
        with self._loop_lock:
            return self._loop.run_until_complete(coro)

    def build_indices_and_constraints(self) -> None:
        self._run(self._client.build_indices_and_constraints())

    def close(self) -> None:
        try:
            self._run(self._client.close())
        finally:
            self._loop.close()

    def add_episode(self, project_id: int, name: str, body: str, source_description: str, reference_time: datetime) -> EpisodeResult:
        result = self._run(
            self._client.add_episode(
                name=name,
                episode_body=body,
                source_description=source_description,
                reference_time=reference_time,
                source=EpisodeType.text,
                group_id=_group_id(project_id),
            )
        )
        return EpisodeResult(
            episode_uuid=result.episode.uuid,
            entities_extracted=len(result.nodes),
            edges_extracted=len(result.edges),
        )

    def search_facts(self, project_id: int, query: str, limit: int = 10) -> list[GraphFact]:
        config = COMBINED_HYBRID_SEARCH_RRF.model_copy(deep=True)
        config.limit = limit
        results = self._run(
            self._client.search_(query=query, config=config, group_ids=[_group_id(project_id)])
        )
        return _facts_from_search_results(results)

    def get_recent_facts(self, project_id: int, limit: int = 50) -> list[GraphFact]:
        group_id = _group_id(project_id)
        # Must be timezone-aware: episodes are stored with an aware `valid_at` (every add_episode
        # caller passes datetime.now(timezone.utc)), and the underlying Cypher query's
        # `valid_at <= $reference_time` silently matches nothing when reference_time is naive
        # (confirmed 2026-08-23 against real Neo4j: retrieve_episodes returned [] with
        # datetime.utcnow() for an episode that demonstrably existed, and returned it correctly
        # with datetime.now(timezone.utc)) — not just the datetime.utcnow() deprecation warning
        # already tracked elsewhere in the roadmap, a real functional bug in this one call site.
        episodes = self._run(
            self._client.retrieve_episodes(reference_time=datetime.now(timezone.utc), last_n=limit, group_ids=[group_id])
        )
        if not episodes:
            return []
        results = self._run(self._client.get_nodes_and_edges_by_episode(episode_uuids=[e.uuid for e in episodes]))
        return _facts_from_search_results(results)
