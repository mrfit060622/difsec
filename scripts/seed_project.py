"""Idempotent: loads projects/<slug>/specialists/*.md and projects/<slug>/project.yaml into the
DB (creating the Project row if needed). Run whenever content under projects/<slug>/ changes.

Usage:
    .venv/Scripts/python.exe scripts/seed_project.py [project_slug]
"""

from __future__ import annotations

import sys

from psycortex.application.demand_service import ensure_project
from psycortex.config import get_settings
from psycortex.infrastructure.config_loader import seed_project_settings, seed_specialists
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlProjectRepository


def seed(project_slug: str) -> None:
    project = ensure_project(project_slug, project_name=project_slug.replace("-", " ").title())
    settings = get_settings()
    with session_scope() as session:
        projects = SqlProjectRepository(session)
        seeded = seed_specialists(projects, settings.projects_root, project_slug, project.id)
        seed_project_settings(projects, settings.projects_root, project_slug, project.id)
        repository_path = projects.get_by_id(project.id).repository_path
    print(f"Seeded {len(seeded)} specialist(s) into project '{project_slug}' (id={project.id}):")
    for specialist in seeded:
        print(f"  - {specialist.key} ({specialist.role})")
    print(f"Context Engine repository_path: {repository_path or '(not configured)'}")


if __name__ == "__main__":
    slug = sys.argv[1] if len(sys.argv) > 1 else "default"
    seed(slug)
