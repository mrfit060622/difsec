"""Unit-level coverage for application/mentor_review_service.py's own safety contract: a timeout,
a malformed JSON response, or an invalid quiz shape (too few/many questions, out-of-range
correct_index) must all degrade to "no review created, nothing raised" — never propagate past
generate_review_for_demand. Driven through the public function's observable outcome
(get_review_for_demand returns None), same convention
tests/integration/test_specialist_runner.py already uses for execute_and_persist's own malformed-
response handling, rather than reaching into private helpers directly.

Full pipeline-level coverage (the flag-off/flag-on/grading paths) lives in
tests/integration/test_demand_completion_and_mentor_review.py; this file is only the parts that
don't need a whole demand/pipeline run to exercise.
"""

from __future__ import annotations

import time

from psycortex.application.demand_service import create_demand, ensure_project
from psycortex.application.mentor_review_service import generate_review_for_demand, get_review_for_demand, list_skill_summary, submit_quiz_answers
from psycortex.config import get_settings
from psycortex.domain.entities import CommitteeDecision, IndividualVerdict, MentorReview, PipelineRun, Project
from psycortex.domain.enums import CommitteeVerdict
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.config_loader import seed_specialists
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlMentorReviewRepository, SqlPipelineRepository, SqlProjectRepository


def _seed_project_with_one_committee_decision(project_slug: str, submitted_by_level: str | None = None) -> tuple[int, int]:
    """Minimal fixture: a real demand with exactly one persisted CommitteeDecision, enough for
    generate_review_for_demand to have real reasoning to work from — full routing/committee
    convocation is exercised by the integration-level test file instead."""
    settings = get_settings()
    with session_scope() as session:
        project = ensure_project(project_slug)
        seed_specialists(SqlProjectRepository(session), settings.projects_root, project_slug, project.id)
    demand = create_demand(
        project_slug, "Some delivered demand", "Some description of the delivered work.", submitted_by_level=submitted_by_level
    )
    with session_scope() as session:
        pipelines = SqlPipelineRepository(session)
        run = pipelines.create_run(PipelineRun(id=None, demand_id=demand.id))
        pipelines.create_committee_decision(
            CommitteeDecision(
                id=None,
                pipeline_run_id=run.id,
                round_number=1,
                change_types=["code_change"],
                participating_specialist_ids=[],
                individual_verdicts=[
                    IndividualVerdict(
                        specialist_id=1,
                        specialist_key="security-engineer",
                        status=CommitteeVerdict.APROVADO,
                        findings="No issues.",
                        risks="",
                        recommendations="",
                        justification="Meets the security checklist for this change type.",
                    )
                ],
                consolidated_verdict=CommitteeVerdict.APROVADO,
                summary="Approved: the change follows the project's own validation convention.",
            )
        )
    return project.id, demand.id


class _SlowProvider:
    def complete(self, request: CompletionRequest) -> CompletionResult:
        time.sleep(0.3)
        return CompletionResult(text="```json\n{}\n```", model="scripted", stop_reason="end_turn", usage=None, raw_response={})


class _MalformedProvider:
    def complete(self, request: CompletionRequest) -> CompletionResult:
        return CompletionResult(text="not json at all", model="scripted", stop_reason="end_turn", usage=None, raw_response={})


class _InvalidQuizShapeProvider:
    """One question (below the 2-question floor) and an out-of-range correct_index — either
    defect alone must be enough to skip the review."""

    def complete(self, request: CompletionRequest) -> CompletionResult:
        text = (
            '```json\n{"explanation_markdown": "Some explanation.", "quiz": '
            '[{"question": "Only one question?", "options": ["a", "b"], "correct_index": 9}], '
            '"confidence": 0.9}\n```'
        )
        return CompletionResult(text=text, model="scripted", stop_reason="end_turn", usage=None, raw_response={})


def test_generate_review_times_out_silently_and_creates_no_row(monkeypatch):
    project_id, demand_id = _seed_project_with_one_committee_decision("mentor-review-timeout-test")
    settings = get_settings()
    monkeypatch.setattr(settings, "mentor_review_timeout_seconds", 0.05)
    monkeypatch.setattr("psycortex.application.mentor_review_service.get_ai_provider", lambda: _SlowProvider())

    generate_review_for_demand(project_id, demand_id)  # must not raise

    assert get_review_for_demand(demand_id, project_id) is None


def test_generate_review_skips_silently_on_malformed_json_response(monkeypatch):
    project_id, demand_id = _seed_project_with_one_committee_decision("mentor-review-malformed-test")
    monkeypatch.setattr("psycortex.application.mentor_review_service.get_ai_provider", lambda: _MalformedProvider())

    generate_review_for_demand(project_id, demand_id)  # must not raise

    assert get_review_for_demand(demand_id, project_id) is None


def test_generate_review_skips_silently_on_invalid_quiz_shape(monkeypatch):
    project_id, demand_id = _seed_project_with_one_committee_decision("mentor-review-invalid-quiz-test")
    monkeypatch.setattr("psycortex.application.mentor_review_service.get_ai_provider", lambda: _InvalidQuizShapeProvider())

    generate_review_for_demand(project_id, demand_id)  # must not raise

    assert get_review_for_demand(demand_id, project_id) is None


VALID_REVIEW = (
    '```json\n{"explanation_markdown": "Validation was added at the boundary.", "quiz": '
    '[{"question": "Why?", "options": ["a", "b"], "correct_index": 0}, '
    '{"question": "What?", "options": ["c", "d"], "correct_index": 1}], "confidence": 0.9}\n```'
)


class _RecordingProvider:
    def __init__(self):
        self.last_system_prompt: str | None = None

    def complete(self, request: CompletionRequest) -> CompletionResult:
        self.last_system_prompt = request.system_prompt
        return CompletionResult(text=VALID_REVIEW, model="scripted", stop_reason="end_turn", usage=None, raw_response={})


def test_generate_review_passes_the_demand_submitter_level_into_the_prompt(monkeypatch):
    project_id, demand_id = _seed_project_with_one_committee_decision("mentor-review-level-test", submitted_by_level="iniciante")
    provider = _RecordingProvider()
    monkeypatch.setattr("psycortex.application.mentor_review_service.get_ai_provider", lambda: provider)

    generate_review_for_demand(project_id, demand_id)

    assert provider.last_system_prompt is not None
    assert "beginner" in provider.last_system_prompt
    assert get_review_for_demand(demand_id, project_id) is not None


def test_generate_review_with_no_level_set_leaves_prompt_unaffected(monkeypatch):
    project_id, demand_id = _seed_project_with_one_committee_decision("mentor-review-no-level-test")
    provider = _RecordingProvider()
    monkeypatch.setattr("psycortex.application.mentor_review_service.get_ai_provider", lambda: provider)

    generate_review_for_demand(project_id, demand_id)

    assert "beginner" not in provider.last_system_prompt
    assert "advanced" not in provider.last_system_prompt


QUIZ = [
    {"question": "q0", "options": ["a", "b"], "correct_index": 0},
    {"question": "q1", "options": ["a", "b"], "correct_index": 0},
]


def _seed_answered_review(project_id: int, demand_id: int, answers: list[int], answered_by: str, answered_by_level: str | None) -> None:
    with session_scope() as session:
        review = SqlMentorReviewRepository(session).create(
            MentorReview(id=None, project_id=project_id, demand_id=demand_id, explanation_markdown="x", quiz=QUIZ)
        )
        SqlMentorReviewRepository(session).submit_answers(review.id, answers, needs_observation=any(a != 0 for a in answers), answered_by=answered_by, answered_by_level=answered_by_level)


def test_list_skill_summary_aggregates_by_analyst_with_recomputed_correctness():
    with session_scope() as session:
        project = SqlProjectRepository(session).create(Project(id=None, slug="skills-summary-test", name="Skills Summary Test"))
    demand_a = create_demand("skills-summary-test", "Demand A", "d")
    demand_b = create_demand("skills-summary-test", "Demand B", "d")
    demand_c = create_demand("skills-summary-test", "Demand C", "d")

    _seed_answered_review(project.id, demand_a.id, [0, 0], "Ana", "avancado")  # 2/2 correct
    _seed_answered_review(project.id, demand_b.id, [0, 1], "Ana", "avancado")  # 1/2 correct
    _seed_answered_review(project.id, demand_c.id, [1, 1], "Beto", "iniciante")  # 0/2 correct

    summary = list_skill_summary(project.id)

    assert {row["analyst"] for row in summary} == {"Ana", "Beto"}
    ana = next(row for row in summary if row["analyst"] == "Ana")
    assert ana["total_answered"] == 2
    assert ana["correct_count"] == 3
    assert ana["total_questions"] == 4
    assert ana["accuracy"] == 0.75
    assert ana["latest_level"] == "avancado"

    beto = next(row for row in summary if row["analyst"] == "Beto")
    assert beto["correct_count"] == 0
    assert beto["accuracy"] == 0.0


def test_list_skill_summary_excludes_reviews_with_no_answered_by():
    with session_scope() as session:
        project = SqlProjectRepository(session).create(Project(id=None, slug="skills-summary-anonymous-test", name="Anon"))
    demand = create_demand("skills-summary-anonymous-test", "Demand", "d")

    _seed_answered_review(project.id, demand.id, [0, 0], answered_by="", answered_by_level=None)

    assert list_skill_summary(project.id) == []


def test_submit_quiz_answers_persists_answered_by_and_level():
    with session_scope() as session:
        project = SqlProjectRepository(session).create(Project(id=None, slug="submit-quiz-answered-by-test", name="x"))
    demand = create_demand("submit-quiz-answered-by-test", "Demand", "d")
    with session_scope() as session:
        SqlMentorReviewRepository(session).create(
            MentorReview(id=None, project_id=project.id, demand_id=demand.id, explanation_markdown="x", quiz=QUIZ)
        )

    updated = submit_quiz_answers(demand.id, project.id, [0, 0], answered_by="Carla", answered_by_level="intermediario")

    assert updated.answered_by == "Carla"
    assert updated.answered_by_level == "intermediario"
