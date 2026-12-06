"""Módulo 15 (Inteligência Evolutiva): analyze_committee_patterns is pure SQL aggregation over
already-persisted CommitteeDecision/IndividualVerdict rows — no LLM call, so these are ordinary
unit tests against the real (test-isolated) DB, same convention as test_metrics_service.py."""

from __future__ import annotations

import uuid

from psycortex.application.evolution_service import MIN_ROUNDS_FOR_SUGGESTION, analyze_committee_patterns, list_suggestions, review_suggestion
from psycortex.domain.entities import CommitteeDecision, Demand, IndividualVerdict, PipelineRun, Project
from psycortex.domain.enums import CommitteeVerdict
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlDemandRepository, SqlPipelineRepository, SqlProjectRepository


def _new_project(session) -> Project:
    return SqlProjectRepository(session).create(Project(id=None, slug=f"evolution-test-{uuid.uuid4().hex[:8]}", name="Evolution Test"))


def _seed_round(session, project_id: int, specialist_key: str, change_type: str, verdict: CommitteeVerdict) -> None:
    demands = SqlDemandRepository(session)
    pipelines = SqlPipelineRepository(session)

    demand = demands.create(Demand(id=None, project_id=project_id, title="Add input validation", description="..."))
    run = pipelines.create_run(PipelineRun(id=None, demand_id=demand.id))
    pipelines.create_committee_decision(
        CommitteeDecision(
            id=None,
            pipeline_run_id=run.id,
            round_number=1,
            change_types=[change_type],
            participating_specialist_ids=[],
            individual_verdicts=[
                IndividualVerdict(
                    specialist_id=1,
                    specialist_key=specialist_key,
                    status=verdict,
                    findings="looks good",
                    risks="",
                    recommendations="",
                    justification="",
                )
            ],
            consolidated_verdict=verdict,
            summary="test",
        )
    )


def test_analyze_committee_patterns_creates_suggestion_after_threshold_clean_approvals():
    with session_scope() as session:
        project = _new_project(session)
        for _ in range(MIN_ROUNDS_FOR_SUGGESTION):
            _seed_round(session, project.id, "security-engineer", "code_change", CommitteeVerdict.APROVADO)

    created = analyze_committee_patterns(project.id)

    assert len(created) == 1
    suggestion = created[0]
    assert suggestion.specialist_key == "security-engineer"
    assert suggestion.change_type == "code_change"
    assert suggestion.supporting_round_count == MIN_ROUNDS_FOR_SUGGESTION
    assert suggestion.status == "proposed"
    assert len(suggestion.evidence_committee_decision_ids) == MIN_ROUNDS_FOR_SUGGESTION


def test_analyze_committee_patterns_is_idempotent_across_calls():
    with session_scope() as session:
        project = _new_project(session)
        for _ in range(MIN_ROUNDS_FOR_SUGGESTION):
            _seed_round(session, project.id, "security-engineer", "code_change", CommitteeVerdict.APROVADO)

    first = analyze_committee_patterns(project.id)
    second = analyze_committee_patterns(project.id)

    assert len(first) == 1
    assert second == []
    assert len(list_suggestions(project.slug)) == 1


def test_analyze_committee_patterns_skips_group_below_threshold():
    with session_scope() as session:
        project = _new_project(session)
        for _ in range(MIN_ROUNDS_FOR_SUGGESTION - 1):
            _seed_round(session, project.id, "security-engineer", "code_change", CommitteeVerdict.APROVADO)

    assert analyze_committee_patterns(project.id) == []


def test_analyze_committee_patterns_skips_group_with_a_blocking_verdict():
    with session_scope() as session:
        project = _new_project(session)
        for _ in range(MIN_ROUNDS_FOR_SUGGESTION - 1):
            _seed_round(session, project.id, "security-engineer", "code_change", CommitteeVerdict.APROVADO)
        _seed_round(session, project.id, "security-engineer", "code_change", CommitteeVerdict.NECESSITA_AJUSTES)

    assert analyze_committee_patterns(project.id) == []


def test_review_suggestion_updates_status_and_enforces_tenant_scope():
    with session_scope() as session:
        project = _new_project(session)
        other_project = _new_project(session)
        for _ in range(MIN_ROUNDS_FOR_SUGGESTION):
            _seed_round(session, project.id, "security-engineer", "code_change", CommitteeVerdict.APROVADO)

    [suggestion] = analyze_committee_patterns(project.id)

    # A different project must never be able to review another project's suggestion.
    assert review_suggestion(suggestion.id, other_project.id, "accepted") is None

    reviewed = review_suggestion(suggestion.id, project.id, "accepted")
    assert reviewed is not None
    assert reviewed.status == "accepted"
    assert reviewed.reviewed_at is not None
    assert list_suggestions(project.slug, status="accepted")[0].id == suggestion.id


def test_list_suggestions_returns_empty_for_unknown_project():
    assert list_suggestions(f"does-not-exist-{uuid.uuid4().hex[:8]}") == []
