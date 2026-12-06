"""application/deployment_service.build_plan — the ordered step list a deploy would run for a
given profile's `targets` list (ADR-0035). This is what the confirmation dialog shows and what
run_deployment actually executes, so its ordering (backups before anything destructive) is the
single guarantee the whole revert story depends on.
"""

from __future__ import annotations

from psycortex.application.deployment_service import build_plan, demand_artifact_directory, suggest_deployment_targets
from psycortex.config import get_settings


def test_iis_only_profile_produces_the_expected_step_order():
    profile = {"targets": [
        {"name": "MyApp", "type": "iis", "enabled": True, "build_command": "dotnet publish", "publish_dir": "C:/publish", "app_pool_name": "MyPool", "physical_path": "C:/inetpub/app"},
    ]}

    names = [s.name for s in build_plan(profile)]

    assert names == ["backup_files:MyApp", "run_build:MyApp", "stop_iis_app_pool:MyApp", "copy_files:MyApp", "start_iis_app_pool:MyApp"]


def test_windows_service_only_profile():
    profile = {"targets": [
        {"name": "MySvc", "type": "windows_service", "enabled": True, "service_name": "MySvc", "install_path": "C:/services/app"},
    ]}

    names = [s.name for s in build_plan(profile)]

    assert names == ["backup_files:MySvc", "stop_windows_service:MySvc", "copy_files:MySvc", "start_windows_service:MySvc"]


def test_multiple_targets_and_database_with_migration():
    profile = {"targets": [
        {"name": "WebApp", "type": "iis", "enabled": True, "build_command": "dotnet publish", "publish_dir": "C:/publish", "app_pool_name": "P", "physical_path": "C:/web"},
        {"name": "WorkerSvc", "type": "windows_service", "enabled": True, "service_name": "S", "install_path": "C:/svc"},
        {"name": "MainDB", "type": "database", "enabled": True, "connection_string": "x", "backup_dir": "C:/backups", "migration_command": "dotnet ef database update"},
    ]}

    names = [s.name for s in build_plan(profile)]

    # Backups (DB then files) always come first — nothing destructive runs before every backup
    # this profile is configured to take has already succeeded.
    assert names.index("backup_database:MainDB") == 0
    assert set(names[1:3]) == {"backup_files:WebApp", "backup_files:WorkerSvc"}
    assert names.index("run_build:WebApp") < names.index("stop_iis_app_pool:WebApp")
    assert names.index("stop_iis_app_pool:WebApp") < names.index("copy_files:WebApp")
    assert names.index("copy_files:WebApp") < names.index("run_db_migration:MainDB")
    assert names.index("run_db_migration:MainDB") < names.index("start_iis_app_pool:WebApp")


def test_database_enabled_without_migration_command_never_adds_a_migration_step():
    profile = {"targets": [{"name": "MainDB", "type": "database", "enabled": True, "connection_string": "x", "backup_dir": "C:/backups"}]}

    names = [s.name for s in build_plan(profile)]

    assert "run_db_migration:MainDB" not in names
    assert "backup_database:MainDB" in names


def test_database_with_migration_scripts_dir_adds_a_migration_step():
    profile = {"targets": [{"name": "MainDB", "type": "database", "enabled": True, "connection_string": "x", "backup_dir": "C:/backups", "migration_scripts_dir": "C:/scripts"}]}

    names = [s.name for s in build_plan(profile)]

    assert "run_db_migration:MainDB" in names


def test_migration_scripts_dir_takes_precedence_over_migration_command_in_the_step_description():
    profile = {"targets": [{
        "name": "MainDB", "type": "database", "enabled": True, "connection_string": "x", "backup_dir": "C:/backups",
        "migration_scripts_dir": "C:/scripts", "migration_command": "dotnet ef database update",
    }]}

    steps = build_plan(profile)

    migration_step = next(s for s in steps if s.name == "run_db_migration:MainDB")
    assert "C:/scripts" in migration_step.description
    assert "dotnet ef" not in migration_step.description


def test_a_disabled_target_never_produces_any_step():
    profile = {"targets": [{"name": "Parked", "type": "iis", "enabled": False, "app_pool_name": "P", "physical_path": "C:/web"}]}

    assert build_plan(profile) == []


def test_targets_filters_to_only_the_named_subset():
    profile = {"targets": [
        {"name": "AppOne", "type": "iis", "enabled": True, "app_pool_name": "P1", "physical_path": "C:/web1"},
        {"name": "AppTwo", "type": "iis", "enabled": True, "app_pool_name": "P2", "physical_path": "C:/web2"},
    ]}

    names = [s.name for s in build_plan(profile, targets=["AppTwo"])]

    assert all("AppTwo" in n for n in names)
    assert not any(n.endswith(":AppOne") for n in names)


def test_empty_profile_produces_no_steps():
    assert build_plan({}) == []
    assert build_plan({"targets": []}) == []


class TestDemandArtifactDirectory:
    """ADR-0038 — a demand's own materialized artifact folder, when it exists, is what
    run_db_migration should actually use, ahead of a target's manually-configured
    migration_scripts_dir."""

    def test_none_when_no_folder_exists(self, tmp_path, monkeypatch):
        monkeypatch.setattr(get_settings(), "demand_artifacts_root", tmp_path)

        assert demand_artifact_directory("acme", 42) is None

    def test_none_when_folder_exists_but_is_empty(self, tmp_path, monkeypatch):
        monkeypatch.setattr(get_settings(), "demand_artifacts_root", tmp_path)
        (tmp_path / "acme" / "42").mkdir(parents=True)

        assert demand_artifact_directory("acme", 42) is None

    def test_returns_the_path_when_it_has_at_least_one_file(self, tmp_path, monkeypatch):
        monkeypatch.setattr(get_settings(), "demand_artifacts_root", tmp_path)
        demand_dir = tmp_path / "acme" / "42"
        demand_dir.mkdir(parents=True)
        (demand_dir / "script.sql").write_text("SELECT 1", encoding="utf-8")

        assert demand_artifact_directory("acme", 42) == str(demand_dir)


def test_build_plan_uses_the_demands_own_artifact_folder_when_it_has_one(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "demand_artifacts_root", tmp_path)
    demand_dir = tmp_path / "acme" / "42"
    demand_dir.mkdir(parents=True)
    (demand_dir / "script.sql").write_text("SELECT 1", encoding="utf-8")
    profile = {"targets": [{
        "name": "MainDB", "type": "database", "enabled": True, "connection_string": "x", "backup_dir": "C:/backups",
        "migration_scripts_dir": "C:/manually-configured",
    }]}

    steps = build_plan(profile, project_slug="acme", demand_id=42)

    migration_step = next(s for s in steps if s.name == "run_db_migration:MainDB")
    assert "demanda #42" in migration_step.description
    assert "manually-configured" not in migration_step.description


def test_build_plan_falls_back_to_the_targets_own_scripts_dir_without_a_demand_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "demand_artifacts_root", tmp_path)
    profile = {"targets": [{
        "name": "MainDB", "type": "database", "enabled": True, "connection_string": "x", "backup_dir": "C:/backups",
        "migration_scripts_dir": "C:/manually-configured",
    }]}

    steps = build_plan(profile, project_slug="acme", demand_id=42)

    migration_step = next(s for s in steps if s.name == "run_db_migration:MainDB")
    assert "manually-configured" in migration_step.description


class TestSuggestDeploymentTargets:
    """ADR-0036 — advisory pre-check for the deploy dialog, never a forced selection."""

    def test_suggests_a_target_whose_name_is_mentioned_in_the_demand_text(self):
        profile = {"targets": [{"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "KYC", "physical_path": "C:/web"}]}

        assert suggest_deployment_targets(profile, "Corrigir bug no fluxo de consulta do KYC") == ["KYC"]

    def test_a_target_name_that_is_a_substring_of_another_word_is_not_suggested(self):
        """The exact ADR-0033 lesson, applied here: "KYC" must never match text that only
        mentions "APP_API" — those are two different targets, and `_` is a word character."""
        profile = {"targets": [
            {"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "KYC", "physical_path": "C:/web"},
            {"name": "APP_API", "type": "iis", "enabled": True, "app_pool_name": "APP_API", "physical_path": "C:/web2"},
        ]}

        suggested = suggest_deployment_targets(profile, "Ajuste no endpoint do APP_API")

        assert suggested == ["APP_API"]

    def test_disabled_targets_are_never_suggested(self):
        profile = {"targets": [{"name": "KYC", "type": "iis", "enabled": False, "app_pool_name": "KYC", "physical_path": "C:/web"}]}

        assert suggest_deployment_targets(profile, "Mudança no KYC") == []

    def test_multiple_matching_targets_are_all_suggested(self):
        profile = {"targets": [
            {"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "KYC", "physical_path": "C:/web"},
            {"name": "AppSvcLegacy", "type": "windows_service", "enabled": True, "service_name": "AppSvcLegacy", "install_path": "C:/svc"},
            {"name": "APP_DB", "type": "database", "enabled": True, "connection_string": "x", "backup_dir": "C:/bkp"},
        ]}

        suggested = suggest_deployment_targets(profile, "Fluxo do KYC também precisa reiniciar o AppSvcLegacy")

        assert set(suggested) == {"KYC", "AppSvcLegacy"}
        assert "APP_DB" not in suggested

    def test_no_text_mention_produces_no_suggestions(self):
        profile = {"targets": [{"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "KYC", "physical_path": "C:/web"}]}

        assert suggest_deployment_targets(profile, "Ajuste em regra de detecção de sanções") == []
