"""Modo Mentor: a post-delivery explanation screen + a 2-4 question comprehension quiz, generated
from a specific demand's *real* Committee reasoning and shown only when
`Project.mentor_review_mode_enabled` is True.

This module is called from exactly one place — application/demand_service.py, right after a
demand's status is durably persisted as COMPLETED — and is never on the critical path of closing
a demand: `generate_review_for_demand` is best-effort and timeout-bounded, and its only side
effect is creating a row in this feature's own `mentor_reviews` table. It never writes to
Demand/PipelineRun/PipelineStage/SpecialistExecution, so turning `mentor_review_mode_enabled`
back off leaves any previously-generated rows harmless and simply unreachable, never breaking an
existing read path.

Reuses the same "technical-mentor" SpecialistDefinition/persona as the pipeline's own Mentor stage
(application/mentor_service.py) rather than introducing a second agent — but calls the AIProvider
directly instead of going through application/specialist_runner.execute_and_persist, since that
helper's SpecialistExecution rows carry an "exactly one of pipeline_stage_id/audit_run_id is set"
invariant that a post-completion call (belonging to neither) would violate.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError

from psycortex.application.system_warning_service import record_system_warning
from psycortex.config import get_settings
from psycortex.container import get_ai_provider, get_repository_provider
from psycortex.domain.entities import MentorReview, SpecialistDefinition
from psycortex.domain.ports import CompletionRequest
from psycortex.infrastructure.llm.json_extract import JsonExtractionError, extract_json
from psycortex.infrastructure.llm.prompt_builder import build_mentor_review_prompt

logger = logging.getLogger(__name__)

_MIN_CONFIDENCE = 0.5
_MIN_QUESTIONS = 2
_MAX_QUESTIONS = 4

_DEFAULT_MENTOR = SpecialistDefinition(
    id=None,
    project_id=0,
    key="technical-mentor",
    role="Technical Mentor",
    system_prompt_body=(
        "You never implement, never review, and never reopen a settled decision. You observe a "
        "completed delivery and produce exactly one prioritized learning topic for the team."
    ),
)


def _find_mentor(specialists: list[SpecialistDefinition]) -> SpecialistDefinition:
    """Same specialist key the pipeline's own Mentor stage looks up
    (application/pipeline_orchestrator.py:_find_mentor) — kept as a local copy rather than an
    import so this module has zero dependency on the orchestrator's internals."""
    return next((s for s in specialists if s.key == "technical-mentor"), _DEFAULT_MENTOR)


def _committee_reasoning_text(committee_decisions: list) -> str:
    """Denormalizes the real, already-persisted CommitteeDecision rows for this demand into plain
    text — the same real reasoning demand_detail.html.j2 already renders, never a re-interpretation
    or a generic summary."""
    parts = []
    for decision in committee_decisions:
        parts.append(f"### Round {decision.round_number} — verdict: {decision.consolidated_verdict}\n{decision.summary}")
        for verdict in decision.individual_verdicts:
            parts.append(f"- {verdict.specialist_key} ({verdict.status}): {verdict.justification or verdict.findings}")
    return "\n".join(parts)


def _validate_quiz(quiz: object) -> bool:
    if not isinstance(quiz, list) or not (_MIN_QUESTIONS <= len(quiz) <= _MAX_QUESTIONS):
        return False
    for item in quiz:
        if not isinstance(item, dict):
            return False
        if not isinstance(item.get("question"), str) or not item["question"].strip():
            return False
        options = item.get("options")
        if not isinstance(options, list) or len(options) < 2 or not all(isinstance(o, str) for o in options):
            return False
        correct_index = item.get("correct_index")
        if not isinstance(correct_index, int) or isinstance(correct_index, bool) or not (0 <= correct_index < len(options)):
            return False
    return True


def generate_review_for_demand(project_id: int, demand_id: int) -> None:
    """Best-effort and timeout-bounded — see module docstring. Never raises: a timeout, a
    malformed model response, an empty explanation, or low self-reported confidence all degrade
    the same way (log and return), never an exception past this function.

    Opens its own repository session on each DB touch (same self-contained-inline-hook shape as
    application/evolution_service.py:analyze_committee_patterns), so calling it from inside the
    caller's own still-open session (application/demand_service.py) never interferes with it.
    """
    try:
        with get_repository_provider() as repos:
            demand = repos.demands.get(demand_id)
            if demand is None:
                return
            if repos.mentor_reviews.get_by_demand(demand_id) is not None:
                return  # already generated once for this demand — never regenerate/overwrite
            mentor_specialist = _find_mentor(repos.projects.list_specialists(project_id))
            run = repos.pipelines.get_run_by_demand(demand_id)
            committee_decisions = repos.pipelines.list_committee_decisions(run.id) if run else []

        reasoning = _committee_reasoning_text(committee_decisions)
        if not reasoning.strip():
            logger.info("demand=%s mentor review skipped: no committee reasoning available to explain", demand_id)
            return

        system_prompt, user_message = build_mentor_review_prompt(mentor_specialist, demand, reasoning, demand.submitted_by_level)
        timeout_seconds = get_settings().mentor_review_timeout_seconds

        def _call():
            return get_ai_provider().complete(
                CompletionRequest(
                    system_prompt=system_prompt,
                    user_message=user_message,
                    metadata={"specialist_key": mentor_specialist.key, "demand_id": str(demand_id)},
                )
            )

        # Deliberately NOT `with ThreadPoolExecutor(...) as pool:` — that context manager's
        # __exit__ calls shutdown(wait=True), which would block THIS call until the AI call
        # actually returns even after future.result() has already timed out, defeating the whole
        # point of a hard timeout. shutdown(wait=False) lets a still-running call finish
        # unobserved in the background instead.
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            result = pool.submit(_call).result(timeout=timeout_seconds)
        except FutureTimeoutError:
            logger.info("demand=%s mentor review generation timed out after %.0fs — skipping", demand_id, timeout_seconds)
            return
        finally:
            pool.shutdown(wait=False)

        parsed = extract_json(result.text)
        explanation = parsed.get("explanation_markdown")
        quiz = parsed.get("quiz")
        confidence = parsed.get("confidence")

        if not isinstance(explanation, str) or not explanation.strip():
            logger.info("demand=%s mentor review skipped: no explanation in model response", demand_id)
            return
        if not _validate_quiz(quiz):
            logger.info("demand=%s mentor review skipped: malformed/out-of-range quiz in model response", demand_id)
            return
        if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) and confidence < _MIN_CONFIDENCE:
            logger.info("demand=%s mentor review skipped: low self-reported confidence (%.2f)", demand_id, confidence)
            return

        with get_repository_provider() as repos:
            repos.mentor_reviews.create(
                MentorReview(id=None, project_id=project_id, demand_id=demand_id, explanation_markdown=explanation, quiz=quiz)
            )
    except JsonExtractionError:
        logger.info("demand=%s mentor review skipped: model response was not valid JSON", demand_id)
    except Exception as exc:  # noqa: BLE001 — this feature must never propagate a failure past this point
        logger.exception("demand=%s mentor review generation failed (non-fatal)", demand_id)
        record_system_warning("mentor_review_service.generate_review_for_demand", str(exc), project_id=project_id, demand_id=demand_id)


def get_review_for_demand(demand_id: int, project_id: int) -> MentorReview | None:
    """`project_id` required (ADR-0010 convention): a review that exists but belongs to a
    different project must read as not-found, same as every other project-scoped lookup."""
    with get_repository_provider() as repos:
        review = repos.mentor_reviews.get_by_demand(demand_id)
        return review if review and review.project_id == project_id else None


def submit_quiz_answers(
    demand_id: int, project_id: int, answers: list[int], answered_by: str | None = None, answered_by_level: str | None = None
) -> MentorReview | None:
    """Grades the quiz and persists the outcome — never touches Demand.status. All-correct leaves
    `needs_observation` False (no additional marker); any wrong answer sets it True, surfaced at
    the project's mentor-reviews panel. Returns None if there's no review to grade (already
    answered, never generated, or belongs to a different project) — the caller treats that as
    "nothing to show", never an error.

    `answered_by`/`answered_by_level` are the self-declared identity/level of whoever is actually
    answering right now (frontend's no-login profile, see domain/enums.py:AnalystLevel) — may
    differ from the demand's own submitter. Both optional/None: a caller that doesn't send them
    just leaves this review out of list_skill_summary's per-analyst aggregation below."""
    with get_repository_provider() as repos:
        review = repos.mentor_reviews.get_by_demand(demand_id)
        if review is None or review.project_id != project_id or review.answers is not None:
            return None
        needs_observation = any(
            index >= len(review.quiz) or answer != review.quiz[index].get("correct_index")
            for index, answer in enumerate(answers)
        ) or len(answers) != len(review.quiz)
        return repos.mentor_reviews.submit_answers(review.id, answers, needs_observation, answered_by, answered_by_level)


def list_needing_observation(project_id: int) -> list[MentorReview]:
    with get_repository_provider() as repos:
        return repos.mentor_reviews.list_needing_observation(project_id)


def _correct_count(review: MentorReview) -> int:
    if review.answers is None:
        return 0
    return sum(
        1 for index, answer in enumerate(review.answers)
        if index < len(review.quiz) and answer == review.quiz[index].get("correct_index")
    )


def list_skill_summary(project_id: int) -> list[dict]:
    """Aggregates every answered Modo Mentor review for this project by `answered_by`, for the
    Skills screen. A pure read-time aggregation over MentorReview rows — no separate "Skill"
    table, same YAGNI discipline as the rest of this codebase's read-heavy features (metrics_
    service, compute_audit_cost_summary). Reviews with no `answered_by` (answered before this
    field existed, or by a caller that never sets it) are grouped under "" and excluded from the
    result — there's no analyst identity to attribute them to.

    Recomputes `correct_count` question by question against each review's own `quiz`, rather
    than reusing `needs_observation` (which only ever records a single "any wrong?" boolean, not
    how many)."""
    with get_repository_provider() as repos:
        reviews = repos.mentor_reviews.list_answered_for_project(project_id)

    by_analyst: dict[str, dict] = {}
    for review in reviews:
        if not review.answered_by:
            continue
        entry = by_analyst.setdefault(
            review.answered_by, {"analyst": review.answered_by, "total_answered": 0, "correct_count": 0, "total_questions": 0, "latest_level": None, "latest_answered_at": None}
        )
        entry["total_answered"] += 1
        entry["correct_count"] += _correct_count(review)
        entry["total_questions"] += len(review.quiz)
        # Reviews come back ordered by answered_at desc (list_answered_for_project) — the first
        # one seen per analyst is therefore their most recent, so latest_level is only ever set
        # once and never overwritten by an older row.
        if entry["latest_answered_at"] is None:
            entry["latest_level"] = review.answered_by_level
            entry["latest_answered_at"] = review.answered_at

    summaries = list(by_analyst.values())
    for entry in summaries:
        entry["accuracy"] = round(entry["correct_count"] / entry["total_questions"], 2) if entry["total_questions"] else None
        entry["latest_answered_at"] = entry["latest_answered_at"].isoformat() if entry["latest_answered_at"] else None
    summaries.sort(key=lambda e: e["analyst"].lower())
    return summaries
