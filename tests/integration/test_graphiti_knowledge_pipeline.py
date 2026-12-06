"""Real Graphiti/Neo4j integration check for Módulo 08 — the successor to the removed
test_knowledge_graph_pipeline_wiring.py (which asserted exact node/edge idempotency against
SqlCodeGraphRepository; that model no longer exists, see docs/decisions/0005). Extraction is now
LLM-driven and non-deterministic, so this test only asserts the shape of the integration (an
episode round-trips, entity resolution across two related episodes doesn't blow up) rather than
exact counts. Skipped automatically unless NEO4J_URI is reachable and real ANTHROPIC_API_KEY/
OPENAI_API_KEY are configured — see the graphiti_memory fixture in tests/conftest.py.
"""

from __future__ import annotations

from datetime import datetime, timezone


def test_add_episode_round_trips_through_get_recent_facts(graphiti_memory):
    adapter, project_id = graphiti_memory

    result = adapter.add_episode(
        project_id=project_id,
        name="test-episode-pydantic",
        # Two named entities the LLM can actually relate ("the registration endpoint" and
        # "pydantic") — a body naming only one entity (e.g. just "uses component: pydantic")
        # correctly extracts that single entity but forms no RELATES_TO edge, since Graphiti's
        # fact model needs two entities to connect (confirmed 2026-08-23 against real
        # Anthropic/Neo4j: entities_extracted=1, edges_extracted=0 for the old body).
        body="Demand: Add input validation to the user registration endpoint\n"
        "- The registration endpoint uses pydantic for request validation.",
        source_description="test",
        reference_time=datetime.now(timezone.utc),
    )

    assert result.episode_uuid

    facts = adapter.get_recent_facts(project_id, limit=50)
    assert isinstance(facts, list)
    # Graphiti's own extraction decides exactly what entities/facts come out of the text above —
    # we only assert that *something* about "pydantic" made it into the graph, not a fixed count.
    assert any("pydantic" in fact.source_name.lower() or "pydantic" in fact.target_name.lower() for fact in facts)


def test_two_episodes_about_the_same_component_do_not_error_on_resolution(graphiti_memory):
    adapter, project_id = graphiti_memory

    now = datetime.now(timezone.utc)
    adapter.add_episode(
        project_id=project_id,
        name="demand-1-knowledge",
        # See test_add_episode_round_trips_through_get_recent_facts above for why each body names
        # two relatable entities (an endpoint + pydantic) instead of just the component alone.
        body="Demand: Add input validation to the user registration endpoint\n"
        "- The registration endpoint uses pydantic for request validation.",
        source_description="test",
        reference_time=now,
    )
    second = adapter.add_episode(
        project_id=project_id,
        name="demand-2-knowledge",
        body="Demand: Add response serialization to the reporting endpoint\n"
        "- The reporting endpoint uses pydantic for typed response serialization.",
        source_description="test",
        reference_time=now,
    )

    assert second.episode_uuid
    facts = adapter.get_recent_facts(project_id, limit=50)
    assert len(facts) >= 1


def test_search_facts_does_not_leak_across_projects(graphiti_memory):
    """ADR-0010: the one piece of today's isolation story that's actually verified against real
    Graphiti/Neo4j, not just the in-memory FakeGraphMemory double (which partitions by a plain
    dict key and would pass this trivially regardless of whether graphiti_adapter.py's own
    group_id scoping is correct). A second project_id is created and cleaned up manually here,
    alongside the one the graphiti_memory fixture already manages and cleans up itself."""
    import uuid

    from graphiti_core.utils.maintenance.graph_data_operations import clear_data

    adapter, project_a_id = graphiti_memory
    project_b_id = uuid.uuid4().int % 1_000_000_000
    now = datetime.now(timezone.utc)

    try:
        adapter.add_episode(
            project_id=project_a_id,
            name="tenant-a-secret",
            body="Demand: Migrate the payments ledger\n- uses component: quetzalcoatl-vault (secrets storage)",
            source_description="test",
            reference_time=now,
        )
        adapter.add_episode(
            project_id=project_b_id,
            name="tenant-b-secret",
            body="Demand: Add response caching\n- uses component: xyzzy-cache-layer (response caching)",
            source_description="test",
            reference_time=now,
        )

        a_facts = adapter.search_facts(project_a_id, "xyzzy-cache-layer", limit=50)
        b_facts = adapter.search_facts(project_b_id, "quetzalcoatl-vault", limit=50)

        assert not any("xyzzy" in f.target_name.lower() or "xyzzy" in f.source_name.lower() for f in a_facts)
        assert not any("quetzalcoatl" in f.target_name.lower() or "quetzalcoatl" in f.source_name.lower() for f in b_facts)
    finally:
        # Route through the adapter's own persistent loop, not a fresh asyncio.run() — see the
        # matching comment in tests/conftest.py's graphiti_memory fixture teardown.
        adapter._run(clear_data(adapter._client.driver, group_ids=[f"project-{project_b_id}"]))  # noqa: SLF001 — mirrors conftest.py's own cleanup
