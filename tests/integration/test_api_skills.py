"""GET /api/projects/{slug}/skills — the JSON route behind the Skills screen
(application/mentor_review_service.py:list_skill_summary). Also covers
POST /api/projects/{slug}/demands/{id}/mentor-review actually persisting answered_by/
answered_by_level (interface/api/routes_mentor_review.py), which is what feeds this aggregation.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from psycortex.domain.entities import Demand, MentorReview, Project
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlDemandRepository, SqlMentorReviewRepository, SqlProjectRepository
from psycortex.main import app

QUIZ = [
    {"question": "Why was validation added?", "options": ["To reject bad input early", "To slow things down"], "correct_index": 0},
]


def _seed_project_demand_and_review(slug: str) -> tuple[int, int]:
    with session_scope() as session:
        project = SqlProjectRepository(session).create(Project(id=None, slug=slug, name="Skills API Test"))
        demand = SqlDemandRepository(session).create(Demand(id=None, project_id=project.id, title="Add input validation", description="d"))
        SqlMentorReviewRepository(session).create(
            MentorReview(id=None, project_id=project.id, demand_id=demand.id, explanation_markdown="x", quiz=QUIZ)
        )
    return project.id, demand.id


def test_skills_endpoint_empty_for_a_project_with_no_answered_reviews():
    _seed_project_demand_and_review("api-skills-empty-test")
    response = TestClient(app).get("/api/projects/api-skills-empty-test/skills")
    assert response.status_code == 200
    assert response.json() == []


def test_skills_endpoint_reflects_a_quiz_answered_via_the_json_api():
    slug = "api-skills-answered-test"
    _project_id, demand_id = _seed_project_demand_and_review(slug)
    client = TestClient(app)

    submitted = client.post(
        f"/api/projects/{slug}/demands/{demand_id}/mentor-review",
        json={"answers": [0], "answered_by": "Dana", "answered_by_level": "avancado"},
    )
    assert submitted.status_code == 200
    assert submitted.json()["answered_by"] == "Dana"
    assert submitted.json()["answered_by_level"] == "avancado"

    summary = client.get(f"/api/projects/{slug}/skills").json()
    assert summary == [
        {
            "analyst": "Dana",
            "total_answered": 1,
            "correct_count": 1,
            "total_questions": 1,
            "accuracy": 1.0,
            "latest_level": "avancado",
            "latest_answered_at": summary[0]["latest_answered_at"],
        }
    ]


def test_skills_endpoint_404s_for_unknown_project():
    response = TestClient(app).get("/api/projects/does-not-exist/skills")
    assert response.status_code == 404
