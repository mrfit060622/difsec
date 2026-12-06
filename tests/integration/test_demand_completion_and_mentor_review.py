"""Regression coverage for application/demand_service.run_pipeline_for_demand — the function that
actually closes a Demand's status to COMPLETED. No other test in this suite calls it directly:
every other pipeline test (tests/e2e/test_example_demand_flow.py included) calls
pipeline_orchestrator.run_demand_pipeline instead, which never touches Demand.status at all — that
happens one layer up, in this exact function. This file exists specifically to close that gap
before Modo Mentor's hook is added to it (see application/demand_service.py's one call site).

Also covers Modo Mentor (post-delivery explanation + quiz, application/mentor_review_service.py)
end to end: silent no-op when off (the default), generation on a well-formed response, silent skip
on a low-confidence response, and quiz grading never affecting Demand.status either way — wrong
answers only ever set MentorReview.needs_observation.
"""

from __future__ import annotations

from pathlib import Path

from psycortex.application.demand_service import create_demand, ensure_project, run_pipeline_for_demand
from psycortex.application.mentor_review_service import get_review_for_demand, list_needing_observation, submit_quiz_answers
from psycortex.config import get_settings
from psycortex.domain.enums import DemandStatus
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.config_loader import seed_specialists
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlDemandRepository, SqlProjectRepository
from tests.fakes import FakeGraphMemory

TITLE = "Add input validation to the user registration endpoint"
DESCRIPTION = (
    "The user registration endpoint currently accepts request bodies without validating field "
    "types or required fields. Add proper input validation, review the change, and document it."
)

IMPLEMENTER_JSON = """```json
{"analysis": "Added a typed validator ahead of the registration handler.", "components_researched": [], "decision_candidate": null}
```"""

APPROVE_JSON = """```json
{"status": "aprovado", "findings": "No blocking issues found.", "risks": "", "recommendations": "", "justification": "Validation now happens at the boundary, matching the project's own convention."}
```"""

MENTOR_STUDY_JSON = """```json
{"theme": "Boundary validation", "level": 1, "selection_criterion": "critical_concept",
 "study_markdown": "Validate at the boundary.", "new_graph_edges": []}
```"""

MENTOR_REVIEW_JSON = """```json
{"explanation_markdown": "The registration endpoint now validates input at the boundary because the Committee found unvalidated data reaching the database layer.",
 "quiz": [
   {"question": "Why was validation added at the boundary?", "options": ["To reject unvalidated data before it reaches the database", "To speed up the endpoint", "To remove the database layer", "To add logging"], "correct_index": 0},
   {"question": "What did the Committee conclude?", "options": ["The change matches the project's own convention", "The change should be reverted", "The change is out of scope", "The change needs a security review"], "correct_index": 0}
 ],
 "confidence": 0.9}
```"""

MENTOR_REVIEW_LOW_CONFIDENCE_JSON = """```json
{"explanation_markdown": "Not enough real reasoning to build a genuine quiz.",
 "quiz": [
   {"question": "placeholder?", "options": ["a", "b"], "correct_index": 0},
   {"question": "placeholder2?", "options": ["a", "b"], "correct_index": 0}
 ],
 "confidence": 0.1}
```"""


class ScriptedAIProvider:
    """Routes by prompt shape, same convention as tests/e2e/test_example_demand_flow.py's
    GenericScriptedAIProvider, extended to distinguish Modo Mentor's review prompt (a different
    task on the same Technical Mentor persona/system_prompt_body) from the pipeline's own
    Mentor-stage study-topic prompt — both prompts contain "Technical Mentor", so the review
    prompt's own distinctive instruction text is checked first.
    """

    def __init__(self, mentor_review_response: str = MENTOR_REVIEW_JSON):
        self.calls: list[str] = []
        self._mentor_review_response = mentor_review_response

    def complete(self, request: CompletionRequest) -> CompletionResult:
        self.calls.append(request.metadata.get("specialist_key", ""))
        if "Real Committee reasoning for this delivery" in request.system_prompt:
            text = self._mentor_review_response
        elif "Technical Mentor" in request.system_prompt:
            text = MENTOR_STUDY_JSON
        elif "Technical Committee" in request.system_prompt:
            text = APPROVE_JSON
        else:
            text = IMPLEMENTER_JSON
        return CompletionResult(text=text, model="scripted-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def _seed_default_project() -> int:
    settings = get_settings()
    with session_scope() as session:
        project = ensure_project("default")
        projects = SqlProjectRepository(session)
        seed_specialists(projects, settings.projects_root, "default", project.id)
    return project.id


def _run_pipeline(monkeypatch, tmp_path: Path, provider: ScriptedAIProvider, mentor_review_mode_enabled: bool) -> int:
    settings = get_settings()
    monkeypatch.setattr(settings, "docs_output_dir", tmp_path)
    graph_memory = FakeGraphMemory()
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: provider)
    monkeypatch.setattr("psycortex.application.demand_service.get_graph_memory", lambda: graph_memory)
    monkeypatch.setattr("psycortex.application.mentor_review_service.get_ai_provider", lambda: provider)

    project_id = _seed_default_project()
    if mentor_review_mode_enabled:
        with session_scope() as session:
            SqlProjectRepository(session).update_mentor_review_mode(project_id, True)

    demand = create_demand("default", TITLE, DESCRIPTION, submitted_by="test_modo_mentor")
    run_pipeline_for_demand(demand.id)
    return demand.id


def test_demand_closes_completed_with_mentor_mode_off_by_default_and_writes_no_mentor_review(monkeypatch, tmp_path):
    """The regression gap this file exists to close: no other test calls
    application.demand_service.run_pipeline_for_demand directly to prove Demand.status actually
    reaches COMPLETED. Also proves Modo Mentor's off-by-default contract: zero mentor_reviews rows
    when the project's flag is left at its default (False)."""
    demand_id = _run_pipeline(monkeypatch, tmp_path, ScriptedAIProvider(), mentor_review_mode_enabled=False)

    with session_scope() as session:
        demand_row = SqlDemandRepository(session).get(demand_id)
        project = SqlProjectRepository(session).get_by_slug("default")
    assert demand_row.status == str(DemandStatus.COMPLETED)
    assert demand_row.completed_at is not None
    assert project.mentor_review_mode_enabled is False
    assert get_review_for_demand(demand_id, project.id) is None


def test_mentor_mode_enabled_generates_review_and_all_correct_answers_need_no_observation(monkeypatch, tmp_path):
    demand_id = _run_pipeline(monkeypatch, tmp_path, ScriptedAIProvider(), mentor_review_mode_enabled=True)

    with session_scope() as session:
        demand_row = SqlDemandRepository(session).get(demand_id)
        project = SqlProjectRepository(session).get_by_slug("default")
    assert demand_row.status == str(DemandStatus.COMPLETED)

    review = get_review_for_demand(demand_id, project.id)
    assert review is not None
    assert "boundary" in review.explanation_markdown.lower()
    assert len(review.quiz) == 2
    assert review.answers is None

    graded = submit_quiz_answers(demand_id, project.id, [q["correct_index"] for q in review.quiz])
    assert graded.needs_observation is False
    with session_scope() as session:
        assert SqlDemandRepository(session).get(demand_id).status == str(DemandStatus.COMPLETED)


def test_mentor_mode_wrong_answer_flags_observation_without_blocking_or_reopening_demand(monkeypatch, tmp_path):
    demand_id = _run_pipeline(monkeypatch, tmp_path, ScriptedAIProvider(), mentor_review_mode_enabled=True)
    with session_scope() as session:
        project = SqlProjectRepository(session).get_by_slug("default")
    review = get_review_for_demand(demand_id, project.id)

    wrong_answers = [(q["correct_index"] + 1) % len(q["options"]) for q in review.quiz]
    graded = submit_quiz_answers(demand_id, project.id, wrong_answers)
    assert graded.needs_observation is True

    with session_scope() as session:
        demand_row = SqlDemandRepository(session).get(demand_id)
    assert demand_row.status == str(DemandStatus.COMPLETED)  # never reopened, never blocked

    assert demand_id in {r.demand_id for r in list_needing_observation(project.id)}


def test_mentor_mode_low_confidence_response_skips_review_silently_demand_still_completes(monkeypatch, tmp_path):
    demand_id = _run_pipeline(
        monkeypatch, tmp_path, ScriptedAIProvider(mentor_review_response=MENTOR_REVIEW_LOW_CONFIDENCE_JSON), mentor_review_mode_enabled=True
    )

    with session_scope() as session:
        demand_row = SqlDemandRepository(session).get(demand_id)
        project = SqlProjectRepository(session).get_by_slug("default")
    assert demand_row.status == str(DemandStatus.COMPLETED)
    assert get_review_for_demand(demand_id, project.id) is None
