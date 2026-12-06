"""ADR-0009 (Auditor): SqlDecisionLedgerQueryRepository is a read-only, denormalized projection
over the existing immutable ledger (SpecialistExecution/CommitteeDecision) — no new storage, no
raw prompt/JSON ever surfaced. This is what the /projects/{slug}/decisions page reads."""

from __future__ import annotations

import uuid

from psycortex.domain.entities import CommitteeDecision, Demand, IndividualVerdict, PipelineRun, PipelineStage, Project, SpecialistExecution
from psycortex.domain.enums import CommitteeVerdict, SpecialistRole, StageStatus, StageType
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import (
    SqlDecisionLedgerQueryRepository,
    SqlDemandRepository,
    SqlPipelineRepository,
    SqlProjectRepository,
)


def _seed_scenario(session):
    slug = f"test-{uuid.uuid4().hex[:8]}"
    projects = SqlProjectRepository(session)
    demands = SqlDemandRepository(session)
    pipelines = SqlPipelineRepository(session)

    project = projects.create(Project(id=None, slug=slug, name="Test Project"))
    demand = demands.create(Demand(id=None, project_id=project.id, title="Add rate limiting to the login endpoint", description="..."))
    run = pipelines.create_run(PipelineRun(id=None, demand_id=demand.id))
    stage = pipelines.create_stage(PipelineStage(id=None, pipeline_run_id=run.id, stage_type=StageType.SPECIALIST_EXECUTION))

    pipelines.create_execution(
        SpecialistExecution(
            id=None,
            pipeline_stage_id=stage.id,
            specialist_id=None,
            specialist_key_snapshot="software-engineer",
            specialist_role_snapshot=str(SpecialistRole.IMPLEMENTER),
            prompt_sent="irrelevant to this test",
            raw_output='```json\n{"analysis": "Added a token-bucket limiter to the login endpoint."}\n```',
            model_used="fake-model",
            status=StageStatus.COMPLETED,
            confidence=0.9,
            confidence_rationale="Well-understood pattern.",
            playbook_snapshot_hash="abc123",
        )
    )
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
                    findings="Rate limiting correctly scoped to the login endpoint only.",
                    risks="",
                    recommendations="",
                    justification="Meets the security checklist for auth-adjacent endpoints.",
                    confidence=0.7,
                )
            ],
            consolidated_verdict=CommitteeVerdict.APROVADO,
            summary="1 specialist reviewed round 1.",
        )
    )
    return project


def test_get_decision_trail_returns_both_specialist_and_committee_records():
    with session_scope() as session:
        project = _seed_scenario(session)
        ledger = SqlDecisionLedgerQueryRepository(session)

        records = ledger.get_decision_trail(project.id)
        assert len(records) == 2

        by_type = {r.decision_type: r for r in records}
        specialist_record = by_type["specialist_analysis"]
        assert specialist_record.specialist_role == "Software Engineer"
        assert "token-bucket limiter" in specialist_record.summary
        assert specialist_record.confidence == 0.9
        assert specialist_record.playbook_snapshot_hash == "abc123"

        committee_record = by_type["committee_verdict"]
        assert committee_record.specialist_role == "Security Engineer"
        assert committee_record.outcome == "aprovado"
        assert committee_record.confidence == 0.7
        assert committee_record.playbook_snapshot_hash is None  # committee prompts don't use playbook guidance


def test_get_decision_trail_filters_by_specialist_role():
    with session_scope() as session:
        project = _seed_scenario(session)
        ledger = SqlDecisionLedgerQueryRepository(session)

        records = ledger.get_decision_trail(project.id, specialist_role="security")
        assert len(records) == 1
        assert records[0].specialist_role == "Security Engineer"


def test_search_decisions_matches_summary_text():
    with session_scope() as session:
        project = _seed_scenario(session)
        ledger = SqlDecisionLedgerQueryRepository(session)

        matches = ledger.search_decisions(project.id, "token-bucket")
        assert len(matches) == 1
        assert matches[0].decision_type == "specialist_analysis"

        assert ledger.search_decisions(project.id, "no such term anywhere") == []


def test_decision_trail_is_scoped_per_project():
    with session_scope() as session:
        project_a = _seed_scenario(session)
        project_b = SqlProjectRepository(session).create(Project(id=None, slug=f"test-{uuid.uuid4().hex[:8]}", name="Other"))
        ledger = SqlDecisionLedgerQueryRepository(session)

        assert len(ledger.get_decision_trail(project_a.id)) == 2
        assert ledger.get_decision_trail(project_b.id) == []
