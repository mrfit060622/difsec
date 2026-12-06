"""Shared test doubles used across multiple test modules — analogous to each test file's local
FakeAIProvider, but graph doubles are used by enough pipeline-level tests to warrant one shared
copy instead of six near-identical ones.
"""

from __future__ import annotations

from datetime import datetime
from itertools import count

from psycortex.domain.ports import EpisodeResult, GraphFact


class FakeGraphMemory:
    """In-memory GraphMemoryPort double — lets pipeline-level tests run without a real
    Neo4j/Graphiti connection. "Extraction" is faked as one GraphFact per non-empty line of the
    episode body, which is enough to prove episodes are written and read back; it says nothing
    about Graphiti's real entity resolution/extraction, which only a real Graphiti+Neo4j
    integration test can verify (see tests/integration/test_graphiti_knowledge_pipeline.py).
    """

    def __init__(self) -> None:
        self._facts_by_project: dict[int, list[GraphFact]] = {}
        self.episodes: list[tuple[int, str, str]] = []  # (project_id, name, body) — for assertions
        self._uuid_counter = count(1)

    def add_episode(self, project_id: int, name: str, body: str, source_description: str, reference_time: datetime) -> EpisodeResult:
        self.episodes.append((project_id, name, body))
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        facts = [GraphFact(source_name=name, target_name=line, relation="mentions") for line in lines]
        self._facts_by_project.setdefault(project_id, []).extend(facts)
        return EpisodeResult(episode_uuid=f"fake-episode-{next(self._uuid_counter)}", entities_extracted=len(facts), edges_extracted=len(facts))

    def search_facts(self, project_id: int, query: str, limit: int = 10) -> list[GraphFact]:
        return self._facts_by_project.get(project_id, [])[:limit]

    def get_recent_facts(self, project_id: int, limit: int = 50) -> list[GraphFact]:
        return self._facts_by_project.get(project_id, [])[-limit:]
