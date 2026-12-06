"""One-time setup: builds Graphiti's Neo4j indices/constraints. Idempotent (safe to re-run) — the
app itself also calls this on every startup (see psycortex/main.py:_lifespan), so running this
script by hand is only needed to fail fast during initial local setup, before starting uvicorn.

Requires Neo4j running (`docker compose up -d neo4j`) and NEO4J_*/OPENAI_API_KEY set in .env.

Usage:
    .venv/Scripts/python.exe scripts/init_graphiti.py
"""

from __future__ import annotations

from psycortex.container import get_graph_memory


def main() -> None:
    get_graph_memory().build_indices_and_constraints()
    print("Graphiti indices/constraints ready.")


if __name__ == "__main__":
    main()
