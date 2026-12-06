"""Decision of 2026-10-14: a latest Committee verdict that is not an approval no longer blocks
a deploy outright — the human deploying can go ahead by naming who confirms and why, and that is
recorded as the run's first step. A reprovada demand stays a hard block. See
application/deployment_service.py:deployment_gate.
"""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from psycortex.application import deployment_service
from psycortex.domain.enums import CommitteeVerdict, DemandStatus

_PROFILE = {"targets": [{"name": "APP", "type": "windows_service", "enabled": True, "service_name": "x", "install_path": "C:/x"}]}


def _repos(demand_status: str, verdict: CommitteeVerdict, created: list):
    def create_run(run):
        run.id = 1
        created.append(run)
        return run

    return SimpleNamespace(
        demands=SimpleNamespace(get=lambda demand_id: SimpleNamespace(id=demand_id, status=demand_status)),
        pipelines=SimpleNamespace(
            get_run_by_demand=lambda demand_id: SimpleNamespace(id=10),
            list_committee_decisions=lambda run_id: [SimpleNamespace(consolidated_verdict=verdict)],
        ),
        projects=SimpleNamespace(get_by_slug=lambda slug: SimpleNamespace(id=1, slug=slug, deployment_profile=_PROFILE)),
        deployments=SimpleNamespace(create_run=create_run),
    )


@pytest.fixture
def setup(monkeypatch):
    created: list = []

    def configure(demand_status=str(DemandStatus.COMPLETED), verdict=CommitteeVerdict.NECESSITA_AJUSTES):
        repos = _repos(demand_status, verdict, created)

        @contextmanager
        def provider():
            yield repos

        monkeypatch.setattr(deployment_service, "get_repository_provider", provider)
        return created

    return configure


def test_blocking_verdict_requires_who_and_why(setup):
    setup()
    gate = deployment_service.deployment_gate(5)
    assert gate.allowed and gate.override_required and gate.verdict == "necessita_ajustes"

    with pytest.raises(ValueError, match="informe quem confirma e o motivo"):
        deployment_service.start_deployment("default", 5, ["APP"])
    with pytest.raises(ValueError, match="informe quem confirma e o motivo"):
        deployment_service.start_deployment("default", 5, ["APP"], "Paulo", "   ")


def test_override_is_recorded_as_the_runs_first_step(setup):
    created = setup()
    deployment_service.start_deployment("default", 5, ["APP"], " Paulo Matos ", " correção urgente em produção ")
    (run,) = created
    (step,) = run.steps
    assert step.name == "override_committee_verdict"
    assert "Paulo Matos" in step.detail and "necessita_ajustes" in step.detail and "correção urgente em produção" in step.detail


def test_plan_still_shows_steps_when_override_is_needed(setup):
    setup()
    steps, gate = deployment_service.plan_deployment("default", 5, ["APP"])
    assert steps and gate.override_required


def test_approved_verdict_needs_no_override(setup):
    created = setup(verdict=CommitteeVerdict.APROVADO)
    deployment_service.start_deployment("default", 5, ["APP"])
    assert created[0].steps == []


def test_reprovada_demand_stays_blocked_even_with_a_reason(setup):
    setup(demand_status=str(DemandStatus.REJECTED))
    with pytest.raises(ValueError, match="reprovada"):
        deployment_service.start_deployment("default", 5, ["APP"], "Paulo", "quero implantar")
    with pytest.raises(ValueError, match="reprovada"):
        deployment_service.plan_deployment("default", 5, ["APP"])
