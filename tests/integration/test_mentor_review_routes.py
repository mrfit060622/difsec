"""HTTP-level coverage for interface/web/routes_mentor_review.py — same TestClient convention as
tests/integration/test_dashboard.py's other page tests. Seeds a MentorReview row directly (no LLM
call needed, same "pure SQL, no scripted AIProvider required" shortcut
test_evolution_suggestions_page_renders_analyzes_and_reviews already uses for its own dashboard
page), since generation itself is already covered end-to-end by
tests/integration/test_demand_completion_and_mentor_review.py and
tests/unit/test_mentor_review_service.py.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from psycortex.domain.entities import Demand, MentorReview, Project
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlDemandRepository, SqlMentorReviewRepository, SqlProjectRepository

QUIZ = [
    {"question": "Why was validation added at the boundary?", "options": ["To reject bad input early", "To slow things down"], "correct_index": 0},
    {"question": "What did the Committee conclude?", "options": ["Approved", "Rejected"], "correct_index": 0},
]


def _seed_project_demand_and_review(slug: str) -> tuple[int, int]:
    with session_scope() as session:
        project = SqlProjectRepository(session).create(Project(id=None, slug=slug, name="Mentor Review Route Test"))
        demand = SqlDemandRepository(session).create(Demand(id=None, project_id=project.id, title="Add input validation", description="d"))
        SqlDemandRepository(session).update_status(demand.id, "completed")
        SqlMentorReviewRepository(session).create(
            MentorReview(
                id=None, project_id=project.id, demand_id=demand.id,
                explanation_markdown="Validation was added at the boundary because the Committee found unvalidated input reaching the database.",
                quiz=QUIZ,
            )
        )
    return project.id, demand.id


def test_mentor_review_page_shows_quiz_then_grades_correct_answers_without_observation():
    project_id, demand_id = _seed_project_demand_and_review("mentor-review-route-correct")
    from psycortex.main import app

    client = TestClient(app)

    page = client.get(f"/projects/mentor-review-route-correct/demands/{demand_id}/mentor-review")
    assert page.status_code == 200
    assert "Validation was added at the boundary" in page.text
    assert "Why was validation added at the boundary?" in page.text

    submitted = client.post(
        f"/projects/mentor-review-route-correct/demands/{demand_id}/mentor-review",
        data={"q0": "0", "q1": "0"},
    )
    assert submitted.status_code == 200
    assert "All answers correct" in submitted.text

    with session_scope() as session:
        review = SqlMentorReviewRepository(session).get_by_demand(demand_id)
    assert review.needs_observation is False
    assert review.answers == [0, 0]


def test_mentor_review_wrong_answer_flags_observation_and_appears_in_pending_panel():
    project_id, demand_id = _seed_project_demand_and_review("mentor-review-route-wrong")
    from psycortex.main import app

    client = TestClient(app)

    submitted = client.post(
        f"/projects/mentor-review-route-wrong/demands/{demand_id}/mentor-review",
        data={"q0": "1", "q1": "0"},
    )
    assert submitted.status_code == 200
    assert "flagged as a" in submitted.text

    pending_page = client.get("/projects/mentor-review-route-wrong/mentor-reviews")
    assert pending_page.status_code == 200
    assert "Add input validation" in pending_page.text

    # Demand.status is never touched by grading, regardless of outcome.
    with session_scope() as session:
        demand_row = SqlDemandRepository(session).get(demand_id)
    assert demand_row.status == "completed"


def test_mentor_review_routes_404_for_unknown_project_or_demand_without_review():
    project_id, demand_id = _seed_project_demand_and_review("mentor-review-route-404")
    with session_scope() as session:
        other_demand = SqlDemandRepository(session).create(Demand(id=None, project_id=project_id, title="No review yet", description="d"))

    from psycortex.main import app

    client = TestClient(app)

    assert client.get("/projects/does-not-exist/mentor-reviews").status_code == 404
    assert client.get(f"/projects/does-not-exist/demands/{demand_id}/mentor-review").status_code == 404
    assert client.get(f"/projects/mentor-review-route-404/demands/{other_demand.id}/mentor-review").status_code == 404


def test_mentor_reviews_pending_panel_empty_state():
    _seed_project_demand_and_review("mentor-review-route-empty")
    from psycortex.main import app

    client = TestClient(app)
    page = client.get("/projects/mentor-review-route-empty/mentor-reviews")
    assert page.status_code == 200
    assert "Nothing needs observation right now." in page.text
