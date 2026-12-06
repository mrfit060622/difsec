"""application/deployment_service.py — orchestration, with every infrastructure/deploy/*.py
operation monkeypatched (never a real PowerShell/IIS/robocopy/SQL Server BACKUP call in this
suite). What this file actually verifies: the Committee-verdict gate, ADR-0035's multi-target
profile (several named IIS apps/services/databases, not one slot per type), that a run only ever
touches the target *names* a human explicitly selected, that backups are recorded before anything
destructive runs, that a failed step stops the run immediately, and that revert uses exactly the
backups its own original run recorded — scoped to the same named targets, never more.
"""

from __future__ import annotations

from psycortex.application import deployment_service as ds
from psycortex.application.demand_service import create_demand, ensure_project
from psycortex.config import get_settings
from psycortex.domain.entities import CommitteeDecision, Demand, PipelineRun
from psycortex.domain.enums import CommitteeVerdict, DemandStatus, DeploymentAction, StageStatus
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlDemandRepository, SqlPipelineRepository, SqlProjectRepository


def _prepare_demand_with_verdict(slug: str, verdict: CommitteeVerdict, profile: dict | None = None) -> Demand:
    project = ensure_project(slug)
    if profile is not None:
        with session_scope() as session:
            SqlProjectRepository(session).update_deployment_profile(project.id, profile)

    demand = create_demand(slug, "Some change", "Some description")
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
                individual_verdicts=[],
                consolidated_verdict=verdict,
                summary="x",
            )
        )
    return demand


class _Ok:
    def __init__(self, backup_path: str | None = None, detail: str = "ok"):
        self.success = True
        self.detail = detail
        self.error = None
        self.backup_path = backup_path
        self.stdout = detail
        self.stderr = ""


class _Fail:
    def __init__(self, error: str = "boom"):
        self.success = False
        self.detail = ""
        self.error = error
        self.backup_path = None
        self.stdout = ""
        self.stderr = error


def _patch_all_ops_success(monkeypatch, db_backup_path="C:/backups/db.bak", files_backup_path="C:/backups/files.zip"):
    monkeypatch.setattr(ds.db_ops, "backup_database", lambda *a, **k: _Ok(backup_path=db_backup_path))
    monkeypatch.setattr(ds.db_ops, "restore_database", lambda *a, **k: _Ok())
    monkeypatch.setattr(ds.db_ops, "run_migration_command", lambda *a, **k: _Ok())
    monkeypatch.setattr(ds.db_ops, "run_migration_scripts", lambda *a, **k: _Ok())
    monkeypatch.setattr(ds.file_ops, "backup_directory", lambda *a, **k: _Ok(backup_path=files_backup_path))
    monkeypatch.setattr(ds.file_ops, "restore_directory", lambda *a, **k: _Ok())
    monkeypatch.setattr(ds.file_ops, "replace_directory", lambda *a, **k: _Ok())
    monkeypatch.setattr(ds.process_ops, "run_command", lambda *a, **k: _Ok())
    monkeypatch.setattr(ds.iis_ops, "stop_app_pool", lambda *a, **k: _Ok())
    monkeypatch.setattr(ds.iis_ops, "start_app_pool", lambda *a, **k: _Ok())
    monkeypatch.setattr(ds.service_ops, "stop_windows_service", lambda *a, **k: _Ok())
    monkeypatch.setattr(ds.service_ops, "start_windows_service", lambda *a, **k: _Ok())


def test_can_deploy_blocks_on_a_rejected_verdict():
    demand = _prepare_demand_with_verdict("deploy-tenant-reproved", CommitteeVerdict.REPROVADO)

    allowed, reason = ds.can_deploy(demand.id, demand.project_id)

    assert allowed is False
    assert "reprovado" in reason.lower()


def test_can_deploy_allows_an_approved_verdict():
    demand = _prepare_demand_with_verdict("deploy-tenant-approved", CommitteeVerdict.APROVADO)

    allowed, reason = ds.can_deploy(demand.id, demand.project_id)

    assert allowed is True
    assert reason is None


def test_can_deploy_blocks_a_demand_a_human_rejected_even_with_an_approved_verdict():
    """ADR-0026: aprovado_com_recomendacoes now routes through NEEDS_HUMAN_REVIEW, and a human can
    reprovar despite that verdict — can_deploy must gate on the demand's own status, not just the
    verdict its last committee round happened to carry."""
    demand = _prepare_demand_with_verdict("deploy-tenant-human-rejected", CommitteeVerdict.APROVADO_COM_RECOMENDACOES)
    with session_scope() as session:
        SqlDemandRepository(session).update_status(demand.id, str(DemandStatus.REJECTED))

    allowed, reason = ds.can_deploy(demand.id, demand.project_id)

    assert allowed is False
    assert "reprovada" in reason.lower()


def test_start_deployment_rejects_a_project_with_no_targets_configured():
    demand = _prepare_demand_with_verdict("deploy-tenant-no-profile", CommitteeVerdict.APROVADO, profile={})

    try:
        ds.start_deployment("deploy-tenant-no-profile", demand.id, targets=["anything"])
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "alvo" in str(exc).lower()


def test_a_migration_scripts_dir_target_calls_run_migration_scripts_not_run_migration_command(monkeypatch):
    _patch_all_ops_success(monkeypatch)
    scripts_calls = []
    command_calls = []
    monkeypatch.setattr(ds.db_ops, "run_migration_scripts", lambda conn, scripts_dir: (scripts_calls.append(scripts_dir), _Ok())[1])
    monkeypatch.setattr(ds.db_ops, "run_migration_command", lambda *a, **k: (command_calls.append(a), _Ok())[1])
    profile = {"targets": [{
        "name": "MainDB", "type": "database", "enabled": True, "connection_string": "x", "backup_dir": "C:/backups",
        "migration_scripts_dir": "C:/scripts",
    }]}
    demand = _prepare_demand_with_verdict("deploy-tenant-scripts-dir", CommitteeVerdict.APROVADO, profile=profile)

    run = ds.start_deployment("deploy-tenant-scripts-dir", demand.id, targets=["MainDB"])
    ds.run_deployment(run.id)

    assert scripts_calls == ["C:/scripts"]
    assert command_calls == []


def test_an_unexpected_exception_in_a_step_fails_the_run_instead_of_leaving_it_stuck_running(monkeypatch):
    """Regression test for the 2026-09-25 incident: a real UnicodeDecodeError inside
    run_migration_scripts (reading a UTF-16 file as UTF-8) was uncaught and crashed the whole
    background deploy task silently — the run's DB row was never updated again, stuck at status
    "running" forever, with no error visible anywhere. Any exception during a step, anticipated
    or not, must still leave the run in a terminal FAILED state with a real error message."""
    _patch_all_ops_success(monkeypatch)
    monkeypatch.setattr(ds.db_ops, "backup_database", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("surpresa inesperada")))
    profile = {"targets": [{"name": "MainDB", "type": "database", "enabled": True, "connection_string": "x", "backup_dir": "C:/backups"}]}
    demand = _prepare_demand_with_verdict("deploy-tenant-unexpected-exc", CommitteeVerdict.APROVADO, profile=profile)

    run = ds.start_deployment("deploy-tenant-unexpected-exc", demand.id, targets=["MainDB"])
    ds.run_deployment(run.id)

    with session_scope() as session:
        from psycortex.infrastructure.db.repositories import SqlDeploymentRepository

        finished = SqlDeploymentRepository(session).get_run(run.id)

    assert finished.status == StageStatus.FAILED
    assert finished.status != StageStatus.RUNNING
    assert "surpresa inesperada" in finished.steps[0].error
    assert "surpresa inesperada" in finished.error


def test_run_deployment_prefers_the_demands_own_artifact_folder_over_the_targets_configured_one(monkeypatch, tmp_path):
    """Regression test (ADR-0038): when application/demand_artifact_service.py has already
    materialized this demand's own files, run_deployment must use exactly that folder — not the
    target's separately, manually-configured migration_scripts_dir — so a diff-review demand
    deploys precisely what it changed, nothing else."""
    _patch_all_ops_success(monkeypatch)
    monkeypatch.setattr(get_settings(), "demand_artifacts_root", tmp_path)
    scripts_calls = []
    monkeypatch.setattr(ds.db_ops, "run_migration_scripts", lambda conn, scripts_dir: (scripts_calls.append(scripts_dir), _Ok())[1])
    profile = {"targets": [{
        "name": "MainDB", "type": "database", "enabled": True, "connection_string": "x", "backup_dir": "C:/backups",
        "migration_scripts_dir": "C:/manually-configured",
    }]}
    demand = _prepare_demand_with_verdict("deploy-tenant-artifact-folder", CommitteeVerdict.APROVADO, profile=profile)
    demand_dir = tmp_path / "deploy-tenant-artifact-folder" / str(demand.id)
    demand_dir.mkdir(parents=True)
    (demand_dir / "fix.sql").write_text("SELECT 1", encoding="utf-8")

    run = ds.start_deployment("deploy-tenant-artifact-folder", demand.id, targets=["MainDB"])
    ds.run_deployment(run.id)

    assert scripts_calls == [str(demand_dir)]


def test_start_deployment_requires_at_least_one_target():
    profile = {"targets": [
        {"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "P", "physical_path": "C:/web"},
    ]}
    demand = _prepare_demand_with_verdict("deploy-tenant-no-targets", CommitteeVerdict.APROVADO, profile=profile)

    try:
        ds.start_deployment("deploy-tenant-no-targets", demand.id)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "alvo" in str(exc).lower()

    try:
        ds.start_deployment("deploy-tenant-no-targets", demand.id, targets=[])
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "alvo" in str(exc).lower()


def test_start_deployment_rejects_a_target_that_is_disabled_or_unknown():
    """ADR-0034/0035: a demand that only changed SQL must never be able to select a disabled or
    nonexistent target — this is the guard that would have refused the real incident's mis-scoped
    deploy before it ran a single step."""
    profile = {"targets": [
        {"name": "KYC", "type": "iis", "enabled": False, "app_pool_name": "P", "physical_path": "C:/web"},
        {"name": "APP_DB", "type": "database", "enabled": True, "connection_string": "x", "backup_dir": "C:/backups"},
    ]}
    demand = _prepare_demand_with_verdict("deploy-tenant-disabled-target", CommitteeVerdict.APROVADO, profile=profile)

    try:
        ds.start_deployment("deploy-tenant-disabled-target", demand.id, targets=["KYC"])
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "kyc" in str(exc).lower()

    try:
        ds.start_deployment("deploy-tenant-disabled-target", demand.id, targets=["does-not-exist"])
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "does-not-exist" in str(exc).lower()


def test_full_deploy_run_records_backups_before_any_destructive_step_and_completes(monkeypatch):
    _patch_all_ops_success(monkeypatch)
    profile = {"targets": [
        {"name": "KYC", "type": "iis", "enabled": True, "build_command": "dotnet publish", "publish_dir": "C:/publish", "app_pool_name": "P", "physical_path": "C:/web", "file_backup_dir": "C:/bkp"},
        {"name": "APP_DB", "type": "database", "enabled": True, "connection_string": "x", "backup_dir": "C:/backups", "migration_command": "migrate"},
    ]}
    demand = _prepare_demand_with_verdict("deploy-tenant-full-run", CommitteeVerdict.APROVADO, profile=profile)

    run = ds.start_deployment("deploy-tenant-full-run", demand.id, targets=["APP_DB", "KYC"])
    ds.run_deployment(run.id)

    with session_scope() as session:
        from psycortex.infrastructure.db.repositories import SqlDeploymentRepository

        finished = SqlDeploymentRepository(session).get_run(run.id)

    assert finished.status == StageStatus.COMPLETED
    assert finished.backup_refs["database:APP_DB"] == "C:/backups/db.bak"
    assert finished.backup_refs["files:KYC"] == "C:/backups/files.zip"
    assert [s.name for s in finished.steps] == [
        "backup_database:APP_DB", "backup_files:KYC", "run_build:KYC", "stop_iis_app_pool:KYC",
        "copy_files:KYC", "run_db_migration:APP_DB", "start_iis_app_pool:KYC",
    ]
    assert all(s.status == StageStatus.COMPLETED for s in finished.steps)


def test_deploy_stops_immediately_on_the_first_failed_step(monkeypatch):
    _patch_all_ops_success(monkeypatch)
    monkeypatch.setattr(ds.file_ops, "replace_directory", lambda *a, **k: _Fail("disco cheio"))
    profile = {"targets": [
        {"name": "KYC", "type": "iis", "enabled": True, "build_command": "dotnet publish", "publish_dir": "C:/publish", "app_pool_name": "P", "physical_path": "C:/web"},
    ]}
    demand = _prepare_demand_with_verdict("deploy-tenant-fails-midway", CommitteeVerdict.APROVADO, profile=profile)

    run = ds.start_deployment("deploy-tenant-fails-midway", demand.id, targets=["KYC"])
    ds.run_deployment(run.id)

    with session_scope() as session:
        from psycortex.infrastructure.db.repositories import SqlDeploymentRepository

        finished = SqlDeploymentRepository(session).get_run(run.id)

    assert finished.status == StageStatus.FAILED
    names = [s.name for s in finished.steps]
    # copy_files:KYC is the failing step — start_iis_app_pool:KYC (which would come after it)
    # must never have run, since restarting on top of a failed copy is exactly the "push through
    # a partial deploy" behavior this module refuses to do.
    assert names == ["backup_files:KYC", "run_build:KYC", "stop_iis_app_pool:KYC", "copy_files:KYC"]
    assert finished.backup_refs["files:KYC"] == "C:/backups/files.zip"


def test_a_multi_target_run_only_touches_the_targets_explicitly_selected(monkeypatch):
    """Direct regression test for the 2026-09-22 incident, generalized to the real environment's
    shape: a project has many targets configured (two IIS apps, a service, a database), but the
    human deploying a SQL-only demand selects only "APP_DB" — nothing belonging to KYC,
    APP_API, or the service may appear anywhere in the run."""
    _patch_all_ops_success(monkeypatch)
    profile = {"targets": [
        {"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "KYC", "physical_path": "C:/web/kyc"},
        {"name": "APP_API", "type": "iis", "enabled": True, "app_pool_name": "APP_API", "physical_path": "C:/web/app_api"},
        {"name": "AppSvcLegacy", "type": "windows_service", "enabled": True, "service_name": "AppSvcLegacy", "install_path": "C:/servico/AppSvcLegacy"},
        {"name": "APP_DB", "type": "database", "enabled": True, "connection_string": "x", "backup_dir": "C:/backups", "migration_command": "migrate"},
    ]}
    demand = _prepare_demand_with_verdict("deploy-tenant-db-only", CommitteeVerdict.APROVADO, profile=profile)

    run = ds.start_deployment("deploy-tenant-db-only", demand.id, targets=["APP_DB"])
    ds.run_deployment(run.id)

    with session_scope() as session:
        from psycortex.infrastructure.db.repositories import SqlDeploymentRepository

        finished = SqlDeploymentRepository(session).get_run(run.id)

    assert finished.status == StageStatus.COMPLETED
    step_names = [s.name for s in finished.steps]
    assert step_names == ["backup_database:APP_DB", "run_db_migration:APP_DB"]
    assert not any("KYC" in ref or "Empresa" in ref for ref in finished.backup_refs)


def test_two_iis_targets_selected_together_get_independent_step_names(monkeypatch):
    _patch_all_ops_success(monkeypatch)
    profile = {"targets": [
        {"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "KYC", "physical_path": "C:/web/kyc"},
        {"name": "APP_API", "type": "iis", "enabled": True, "app_pool_name": "APP_API", "physical_path": "C:/web/app_api"},
    ]}
    demand = _prepare_demand_with_verdict("deploy-tenant-two-iis", CommitteeVerdict.APROVADO, profile=profile)

    run = ds.start_deployment("deploy-tenant-two-iis", demand.id, targets=["KYC", "APP_API"])
    ds.run_deployment(run.id)

    with session_scope() as session:
        from psycortex.infrastructure.db.repositories import SqlDeploymentRepository

        finished = SqlDeploymentRepository(session).get_run(run.id)

    assert finished.status == StageStatus.COMPLETED
    assert finished.backup_refs["files:KYC"] == "C:/backups/files.zip"
    assert finished.backup_refs["files:APP_API"] == "C:/backups/files.zip"
    step_names = [s.name for s in finished.steps]
    assert step_names.count("stop_iis_app_pool:KYC") == 1
    assert step_names.count("stop_iis_app_pool:APP_API") == 1


def test_revert_uses_exactly_the_backups_the_original_run_recorded(monkeypatch):
    _patch_all_ops_success(monkeypatch, db_backup_path="C:/backups/original-db.bak", files_backup_path="C:/backups/original-files.zip")
    profile = {"targets": [
        {"name": "KYC", "type": "iis", "enabled": True, "build_command": "dotnet publish", "publish_dir": "C:/publish", "app_pool_name": "P", "physical_path": "C:/web"},
        {"name": "APP_DB", "type": "database", "enabled": True, "connection_string": "x", "backup_dir": "C:/backups"},
    ]}
    demand = _prepare_demand_with_verdict("deploy-tenant-revert", CommitteeVerdict.APROVADO, profile=profile)
    run = ds.start_deployment("deploy-tenant-revert", demand.id, targets=["APP_DB", "KYC"])
    ds.run_deployment(run.id)

    restore_calls = []
    monkeypatch.setattr(ds.db_ops, "restore_database", lambda conn, path: (restore_calls.append(("db", path)), _Ok())[1])
    monkeypatch.setattr(ds.file_ops, "restore_directory", lambda path, dest: (restore_calls.append(("files", path)), _Ok())[1])

    revert_run = ds.start_revert(run.id)
    ds.execute_revert(revert_run.id)

    with session_scope() as session:
        from psycortex.infrastructure.db.repositories import SqlDeploymentRepository

        repo = SqlDeploymentRepository(session)
        finished_revert = repo.get_run(revert_run.id)
        original_after = repo.get_run(run.id)

    assert finished_revert.action == DeploymentAction.REVERT
    assert finished_revert.status == StageStatus.COMPLETED
    assert ("db", "C:/backups/original-db.bak") in restore_calls
    assert ("files", "C:/backups/original-files.zip") in restore_calls
    assert original_after.reverted_by_run_id == revert_run.id


def test_revert_of_a_database_only_run_never_stops_or_starts_iis(monkeypatch):
    _patch_all_ops_success(monkeypatch)
    profile = {"targets": [
        {"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "P", "physical_path": "C:/web"},
        {"name": "APP_DB", "type": "database", "enabled": True, "connection_string": "x", "backup_dir": "C:/backups"},
    ]}
    demand = _prepare_demand_with_verdict("deploy-tenant-db-only-revert", CommitteeVerdict.APROVADO, profile=profile)
    run = ds.start_deployment("deploy-tenant-db-only-revert", demand.id, targets=["APP_DB"])
    ds.run_deployment(run.id)

    iis_calls = []
    monkeypatch.setattr(ds.iis_ops, "stop_app_pool", lambda *a, **k: (iis_calls.append("stop"), _Ok())[1])
    monkeypatch.setattr(ds.iis_ops, "start_app_pool", lambda *a, **k: (iis_calls.append("start"), _Ok())[1])

    revert_run = ds.start_revert(run.id)
    ds.execute_revert(revert_run.id)

    with session_scope() as session:
        from psycortex.infrastructure.db.repositories import SqlDeploymentRepository

        finished_revert = SqlDeploymentRepository(session).get_run(revert_run.id)

    assert finished_revert.status == StageStatus.COMPLETED
    assert iis_calls == []
    assert [s.name for s in finished_revert.steps] == ["restore_database:APP_DB"]


def test_start_deployment_refuses_a_database_target_pointing_at_psycortexs_own_database():
    """Regression test for the 2026-09-25 incident: a human editing a target's type in Settings
    left its connection string pointing at PsyCortex's own operational database — deploying
    against it would let a future revert RESTORE DATABASE WITH REPLACE over the app's own data.
    start_deployment must refuse this outright, regardless of how the connection string got that
    way."""
    from psycortex.config import get_settings

    own_connection_string = get_settings().database_url
    profile = {"targets": [
        {"name": "Perigoso", "type": "database", "enabled": True, "connection_string": own_connection_string, "backup_dir": "C:/backups"},
    ]}
    demand = _prepare_demand_with_verdict("deploy-tenant-self-targeting", CommitteeVerdict.APROVADO, profile=profile)

    try:
        ds.start_deployment("deploy-tenant-self-targeting", demand.id, targets=["Perigoso"])
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "próprio banco de dados" in str(exc).lower()


def test_test_database_connection_refuses_a_connection_string_pointing_at_psycortexs_own_database():
    from psycortex.config import get_settings

    own_connection_string = get_settings().database_url

    result = ds.test_database_connection(own_connection_string)

    assert result.success is False
    assert result.self_targeting is True


def test_test_database_connection_for_target_uses_the_stored_secret_never_sent_by_the_frontend(monkeypatch):
    """The Settings form never has the real stored connection string (only a redacted display
    value) — testing an *existing* target's connection must resolve it server-side by name."""
    profile = {"targets": [
        {"name": "APP_DB", "type": "database", "enabled": True, "connection_string": "mssql+pyodbc://sa:x@otherhost/OtherDb?driver=ODBC+Driver+17+for+SQL+Server"},
    ]}
    demand = _prepare_demand_with_verdict("deploy-tenant-test-conn", CommitteeVerdict.APROVADO, profile=profile)

    seen: list[str] = []
    monkeypatch.setattr(ds.db_ops, "test_connection", lambda cs: (seen.append(cs), _Ok())[1])

    result = ds.test_database_connection_for_target("deploy-tenant-test-conn", "APP_DB")

    assert result.success is True
    assert seen == ["mssql+pyodbc://sa:x@otherhost/OtherDb?driver=ODBC+Driver+17+for+SQL+Server"]


def test_test_database_connection_for_target_rejects_an_unknown_target():
    demand = _prepare_demand_with_verdict("deploy-tenant-test-conn-missing", CommitteeVerdict.APROVADO, profile={"targets": []})

    try:
        ds.test_database_connection_for_target("deploy-tenant-test-conn-missing", "does-not-exist")
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "não encontrado" in str(exc).lower()


def test_reverting_a_run_with_no_backups_is_refused():
    demand = _prepare_demand_with_verdict("deploy-tenant-no-backup-revert", CommitteeVerdict.APROVADO, profile={})
    with session_scope() as session:
        from psycortex.infrastructure.db.repositories import SqlDeploymentRepository
        from psycortex.domain.entities import DeploymentRun

        run = SqlDeploymentRepository(session).create_run(
            DeploymentRun(id=None, project_id=demand.project_id, demand_id=demand.id, action=DeploymentAction.DEPLOY)
        )

    try:
        ds.start_revert(run.id)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "backup" in str(exc).lower()
