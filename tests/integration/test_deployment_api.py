"""POST/GET /api/projects/{slug}/... deployment routes — wiring and the Committee-verdict trust
boundary enforced server-side. Infrastructure/deploy/*.py operations are monkeypatched (see
tests/unit/test_deployment_service.py for the orchestration logic itself); this file only
exercises the HTTP layer, including ADR-0035's multi-target `targets` query param.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from psycortex.application import deployment_service as ds
from psycortex.application.demand_service import create_demand, ensure_project
from psycortex.domain.entities import CommitteeDecision, PipelineRun
from psycortex.domain.enums import CommitteeVerdict
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlPipelineRepository, SqlProjectRepository
from psycortex.main import app


def _client() -> TestClient:
    return TestClient(app)


def _prepare_demand(slug: str, verdict: CommitteeVerdict, profile: dict | None = None, title: str = "Change", description: str = "Description"):
    project = ensure_project(slug)
    if profile is not None:
        with session_scope() as session:
            SqlProjectRepository(session).update_deployment_profile(project.id, profile)

    demand = create_demand(slug, title, description)
    with session_scope() as session:
        pipelines = SqlPipelineRepository(session)
        run = pipelines.create_run(PipelineRun(id=None, demand_id=demand.id))
        pipelines.create_committee_decision(
            CommitteeDecision(
                id=None, pipeline_run_id=run.id, round_number=1, change_types=["code_change"],
                participating_specialist_ids=[], individual_verdicts=[], consolidated_verdict=verdict, summary="x",
            )
        )
    return demand


def test_deployment_plan_reports_not_allowed_for_a_rejected_verdict():
    demand = _prepare_demand("deploy-api-rejected", CommitteeVerdict.REPROVADO)

    response = _client().get(f"/api/projects/deploy-api-rejected/demands/{demand.id}/deployment-plan")

    assert response.status_code == 200
    body = response.json()
    assert body["allowed"] is False
    assert body["steps"] == []


def test_deployment_plan_reports_allowed_and_steps_for_an_approved_verdict_with_profile():
    profile = {"targets": [{"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "P", "physical_path": "C:/web"}]}
    demand = _prepare_demand("deploy-api-approved", CommitteeVerdict.APROVADO, profile=profile)

    response = _client().get(f"/api/projects/deploy-api-approved/demands/{demand.id}/deployment-plan")

    assert response.status_code == 200
    body = response.json()
    assert body["allowed"] is True
    assert [s["name"] for s in body["steps"]] == ["backup_files:KYC", "stop_iis_app_pool:KYC", "copy_files:KYC", "start_iis_app_pool:KYC"]


def test_deployment_plan_can_be_scoped_to_one_of_several_targets():
    profile = {"targets": [
        {"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "P", "physical_path": "C:/web"},
        {"name": "APP_API", "type": "iis", "enabled": True, "app_pool_name": "P2", "physical_path": "C:/web2"},
    ]}
    demand = _prepare_demand("deploy-api-scoped-plan", CommitteeVerdict.APROVADO, profile=profile)

    response = _client().get(f"/api/projects/deploy-api-scoped-plan/demands/{demand.id}/deployment-plan", params={"targets": ["APP_API"]})

    assert response.status_code == 200
    step_names = [s["name"] for s in response.json()["steps"]]
    assert all("APP_API" in n for n in step_names)
    assert not any(n.endswith(":KYC") for n in step_names)


def test_start_deployment_rejects_a_rejected_verdict_with_400():
    demand = _prepare_demand(
        "deploy-api-start-rejected", CommitteeVerdict.REPROVADO,
        profile={"targets": [{"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "P", "physical_path": "C:/web"}]},
    )

    response = _client().post(
        f"/api/projects/deploy-api-start-rejected/demands/{demand.id}/deployments", params={"targets": ["KYC"]}
    )

    assert response.status_code == 400


def test_start_deployment_rejects_missing_targets_with_400():
    demand = _prepare_demand(
        "deploy-api-no-targets", CommitteeVerdict.APROVADO,
        profile={"targets": [{"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "P", "physical_path": "C:/web"}]},
    )

    response = _client().post(f"/api/projects/deploy-api-no-targets/demands/{demand.id}/deployments")

    assert response.status_code == 400
    assert "alvo" in response.json()["detail"].lower()


def test_get_deployment_targets_lists_the_profiles_enabled_targets_with_type():
    _prepare_demand(
        "deploy-api-targets-list",
        CommitteeVerdict.APROVADO,
        profile={"targets": [
            {"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "P", "physical_path": "C:/web"},
            {"name": "APP_DB", "type": "database", "enabled": True, "connection_string": "x", "backup_dir": "C:/backups"},
            {"name": "PARKED", "type": "iis", "enabled": False, "app_pool_name": "Q", "physical_path": "C:/web2"},
        ]},
    )

    response = _client().get("/api/projects/deploy-api-targets-list/deployment-targets")

    assert response.status_code == 200
    targets = response.json()["targets"]
    assert sorted((t["name"], t["type"]) for t in targets) == [("APP_DB", "database"), ("KYC", "iis")]


def test_get_deployment_targets_marks_suggested_targets_when_demand_id_is_given():
    demand = _prepare_demand(
        "deploy-api-suggestions",
        CommitteeVerdict.APROVADO,
        profile={"targets": [
            {"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "KYC", "physical_path": "C:/web"},
            {"name": "APP_API", "type": "iis", "enabled": True, "app_pool_name": "APP_API", "physical_path": "C:/web2"},
        ]},
        title="Ajuste no APP_API",
        description="Corrige validação de payload",
    )

    response = _client().get("/api/projects/deploy-api-suggestions/deployment-targets", params={"demand_id": demand.id})

    assert response.status_code == 200
    targets = {t["name"]: t["suggested"] for t in response.json()["targets"]}
    assert targets == {"KYC": False, "APP_API": True}


def test_get_deployment_targets_without_demand_id_never_marks_anything_suggested():
    _prepare_demand(
        "deploy-api-no-suggestions",
        CommitteeVerdict.APROVADO,
        profile={"targets": [{"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "KYC", "physical_path": "C:/web"}]},
    )

    response = _client().get("/api/projects/deploy-api-no-suggestions/deployment-targets")

    assert all(t["suggested"] is False for t in response.json()["targets"])


def test_test_connection_route_refuses_a_self_targeting_connection_string():
    from psycortex.config import get_settings

    _prepare_demand("deploy-api-test-conn-self", CommitteeVerdict.APROVADO)

    response = _client().post(
        "/api/projects/deploy-api-test-conn-self/deployment-targets/test-connection",
        json={"connection_string": get_settings().database_url},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is False
    assert body["self_targeting"] is True


def test_test_connection_route_succeeds_against_a_working_connection(monkeypatch):
    _prepare_demand("deploy-api-test-conn-ok", CommitteeVerdict.APROVADO)
    monkeypatch.setattr(
        ds.db_ops, "test_connection",
        lambda cs: type("R", (), {"success": True, "detail": "ok", "error": None})(),
    )

    response = _client().post(
        "/api/projects/deploy-api-test-conn-ok/deployment-targets/test-connection",
        json={"connection_string": "mssql+pyodbc://sa:x@otherhost/OtherDb?driver=ODBC+Driver+17+for+SQL+Server"},
    )

    assert response.status_code == 200
    assert response.json()["success"] is True


def test_test_connection_route_requires_one_of_the_two_fields():
    _prepare_demand("deploy-api-test-conn-missing-fields", CommitteeVerdict.APROVADO)

    response = _client().post("/api/projects/deploy-api-test-conn-missing-fields/deployment-targets/test-connection", json={})

    assert response.status_code == 400


def test_start_deployment_and_get_run_end_to_end(monkeypatch):
    monkeypatch.setattr(ds.file_ops, "backup_directory", lambda *a, **k: type("R", (), {"success": True, "detail": "ok", "error": None, "backup_path": "C:/b.zip"})())
    monkeypatch.setattr(ds.file_ops, "replace_directory", lambda *a, **k: type("R", (), {"success": True, "detail": "ok", "error": None})())
    monkeypatch.setattr(ds.iis_ops, "stop_app_pool", lambda *a, **k: type("R", (), {"success": True, "detail": "ok", "error": None})())
    monkeypatch.setattr(ds.iis_ops, "start_app_pool", lambda *a, **k: type("R", (), {"success": True, "detail": "ok", "error": None})())
    profile = {"targets": [{"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "P", "physical_path": "C:/web"}]}
    demand = _prepare_demand("deploy-api-full", CommitteeVerdict.APROVADO_COM_RECOMENDACOES, profile=profile)

    client = _client()
    started = client.post(f"/api/projects/deploy-api-full/demands/{demand.id}/deployments", params={"targets": ["KYC"]})
    assert started.status_code == 201
    run_id = started.json()["deployment_run_id"]

    detail = client.get(f"/api/projects/deploy-api-full/deployments/{run_id}").json()
    assert detail["status"] == "completed"
    assert detail["backup_refs"]["files:KYC"] == "C:/b.zip"

    listed = client.get("/api/projects/deploy-api-full/deployments").json()
    assert any(r["id"] == run_id for r in listed)


def test_deployment_endpoints_404_for_unknown_project():
    client = _client()
    assert client.get("/api/projects/does-not-exist/demands/1/deployment-plan").status_code == 404
    assert client.post("/api/projects/does-not-exist/demands/1/deployments").status_code == 404
    assert client.get("/api/projects/does-not-exist/deployments").status_code == 404
    assert client.get("/api/projects/does-not-exist/deployments/1").status_code == 404
    assert client.get("/api/projects/does-not-exist/deployment-targets").status_code == 404
