"""Módulo 08 — Knowledge Graph. Feeds two independent sources of structural/semantic fact about
the target project into the unified Graphiti memory graph (GraphMemoryPort) as episodes — Graphiti
itself is responsible for entity/fact extraction and deduplication, see docs/decisions/0005.

1. Semantic episode — derived from what knowledge_service.py already extracted this demand
   (ResearchedComponent, TechnicalDecision): zero new parsing, just a new way to persist data
   that was already flowing through the pipeline.
2. Structural episode — derived from structural_graph_extractor.py's best-effort Python import
   scan of the repository (only runs when a repository_path is configured). The scan itself is
   unchanged from before — only the write destination moved from SQL rows to a Graphiti episode.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from psycortex.domain.entities import Demand, ResearchedComponent, TechnicalDecision
from psycortex.domain.ports import EpisodeResult, GraphMemoryPort
from psycortex.infrastructure.context.structural_graph_extractor import extract_structural_edges


def register_semantic_episode_from_knowledge(
    graph_memory: GraphMemoryPort,
    project_id: int,
    demand: Demand,
    components: list[ResearchedComponent],
    decisions: list[TechnicalDecision],
) -> EpisodeResult | None:
    if not components and not decisions:
        return None

    lines = [f"Demand: {demand.title}"]
    for component in components:
        lines.append(f"- uses component: {component.name} ({component.reason})")
    for decision in decisions:
        lines.append(f"- decided: {decision.title} ({decision.decision})")

    return graph_memory.add_episode(
        project_id=project_id,
        name=f"demand-{demand.id}-knowledge",
        body="\n".join(lines),
        source_description="knowledge registration stage",
        reference_time=datetime.now(timezone.utc),
    )


def register_structural_episode(graph_memory: GraphMemoryPort, project_id: int, repository_path: str) -> EpisodeResult | None:
    facts = extract_structural_edges(Path(repository_path))
    if not facts:
        return None

    lines = [f"{fact.from_path} imports {fact.to_path} ({fact.evidence})" for fact in facts]

    return graph_memory.add_episode(
        project_id=project_id,
        name="structural-imports-scan",
        body="\n".join(lines),
        source_description="structural graph extractor",
        reference_time=datetime.now(timezone.utc),
    )
