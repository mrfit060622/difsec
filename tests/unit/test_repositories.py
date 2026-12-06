"""Phase 1 acceptance check: the DB layer round-trips a Project + Demand correctly."""

from __future__ import annotations

import uuid

from psycortex.domain.entities import Demand, Project
from psycortex.domain.enums import DemandStatus
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlDemandRepository, SqlProjectRepository


def test_project_and_demand_round_trip():
    slug = f"test-{uuid.uuid4().hex[:8]}"
    with session_scope() as session:
        projects = SqlProjectRepository(session)
        demands = SqlDemandRepository(session)

        project = projects.create(Project(id=None, slug=slug, name="Test Project"))
        assert project.id is not None

        demand = demands.create(
            Demand(
                id=None,
                project_id=project.id,
                title="Add input validation",
                description="Add input validation to the registration endpoint.",
                status=DemandStatus.PENDING,
            )
        )
        assert demand.id is not None
        assert demand.status == "pending"

    with session_scope() as session:
        demands = SqlDemandRepository(session)
        fetched = demands.get(demand.id)
        assert fetched is not None
        assert fetched.title == "Add input validation"

        demands.update_status(demand.id, DemandStatus.COMPLETED)

    with session_scope() as session:
        demands = SqlDemandRepository(session)
        fetched = demands.get(demand.id)
        assert fetched.status == "completed"
