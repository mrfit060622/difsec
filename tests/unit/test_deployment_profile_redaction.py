"""infrastructure/deploy/profile_redaction.py — deployment_profile can legally hold real DB
connection strings, one per target of type "database" (profile["targets"][i]["connection_string"]
under ADR-0035's multi-target schema), a secret in practice. Every read path that sends a Project
out over the API must never leak it — this is the one test file in the whole deployment module
that must never be weakened, since it is the entire reason the profile is safe to store at all.
"""

from __future__ import annotations

from psycortex.domain.entities import Project
from psycortex.infrastructure.deploy.profile_redaction import merge_deployment_profile, project_for_api, redact_deployment_profile


def test_connection_string_credentials_are_stripped():
    profile = {"targets": [{"name": "APP_DB", "type": "database", "enabled": True, "connection_string": "mssql+pyodbc://sa:SuperSecret123@dbhost/targetdb"}]}

    redacted = redact_deployment_profile(profile)

    assert "SuperSecret123" not in str(redacted)
    assert redacted["targets"][0]["connection_string_configured"] is True
    assert "dbhost" in redacted["targets"][0]["connection_string"]  # host is fine to show


def test_credential_free_connection_string_is_left_as_is():
    profile = {"targets": [{"name": "APP_DB", "type": "database", "enabled": True, "connection_string": r"mssql+pyodbc://localhost\PH/psycortex?trusted_connection=yes"}]}

    redacted = redact_deployment_profile(profile)

    assert redacted["targets"][0]["connection_string"] == profile["targets"][0]["connection_string"]


def test_only_database_targets_are_touched_iis_and_service_targets_pass_through():
    profile = {"targets": [
        {"name": "KYC", "type": "iis", "enabled": True, "physical_path": "C:/web"},
        {"name": "APP_DB", "type": "database", "enabled": True, "connection_string": "mssql+pyodbc://sa:Secret@host/db"},
    ]}

    redacted = redact_deployment_profile(profile)

    assert redacted["targets"][0] == {"name": "KYC", "type": "iis", "enabled": True, "physical_path": "C:/web"}
    assert "Secret" not in str(redacted["targets"][1])


def test_empty_or_missing_profile_is_a_no_op():
    assert redact_deployment_profile({}) == {}
    assert redact_deployment_profile({"targets": []}) == {"targets": []}


def test_project_for_api_never_leaks_the_password_anywhere_in_the_serialized_object():
    project = Project(
        id=1,
        slug="acme",
        name="Acme",
        deployment_profile={"targets": [{"name": "APP_DB", "type": "database", "enabled": True, "connection_string": "mssql+pyodbc://sa:LeakMe@host/db"}]},
    )

    safe = project_for_api(project)

    # Serialize the way a route actually would, and check the raw text — not just the one field
    # a hand-written assertion might think to check.
    import json

    from fastapi.encoders import jsonable_encoder

    serialized = json.dumps(jsonable_encoder(safe))
    assert "LeakMe" not in serialized
    # The original object passed in must be untouched — project_for_api must never mutate its
    # input, since the caller may still need the real profile for the write path.
    assert project.deployment_profile["targets"][0]["connection_string"] == "mssql+pyodbc://sa:LeakMe@host/db"


def test_merge_preserves_the_real_connection_string_when_the_new_payload_omits_it():
    old = {"targets": [{"name": "APP_DB", "type": "database", "enabled": True, "connection_string": "mssql+pyodbc://sa:RealSecret@host/db", "backup_dir": "C:/old"}]}
    # Simulates a settings form round-tripping what GET returned (redacted) plus one real edit —
    # it never includes connection_string at all since the user didn't type a new one, and always
    # resends the whole targets array (matched back to the stored one by name).
    incoming = {"targets": [{"name": "APP_DB", "type": "database", "enabled": True, "backup_dir": "C:/new"}]}

    merged = merge_deployment_profile(old, incoming)

    assert merged["targets"][0]["connection_string"] == "mssql+pyodbc://sa:RealSecret@host/db"
    assert merged["targets"][0]["backup_dir"] == "C:/new"


def test_merge_does_overwrite_the_connection_string_when_the_new_payload_actually_sends_one():
    old = {"targets": [{"name": "APP_DB", "type": "database", "connection_string": "mssql+pyodbc://sa:Old@host/db"}]}
    incoming = {"targets": [{"name": "APP_DB", "type": "database", "connection_string": "mssql+pyodbc://sa:New@host/db"}]}

    merged = merge_deployment_profile(old, incoming)

    assert merged["targets"][0]["connection_string"] == "mssql+pyodbc://sa:New@host/db"


def test_merge_strips_the_synthetic_configured_flag_so_it_is_never_persisted():
    old = {"targets": [{"name": "APP_DB", "type": "database", "connection_string": "mssql+pyodbc://sa:Real@host/db"}]}
    incoming = {"targets": [{"name": "APP_DB", "type": "database", "connection_string_configured": True, "backup_dir": "C:/x"}]}

    merged = merge_deployment_profile(old, incoming)

    assert "connection_string_configured" not in merged["targets"][0]
    assert merged["targets"][0]["connection_string"] == "mssql+pyodbc://sa:Real@host/db"


def test_merge_adds_a_brand_new_target_not_present_in_the_old_profile():
    old = {"targets": [{"name": "APP_DB", "type": "database", "enabled": True}]}
    incoming = {"targets": [{"name": "APP_DB", "type": "database", "enabled": True}, {"name": "KYC", "type": "iis", "enabled": True, "app_pool_name": "P"}]}

    merged = merge_deployment_profile(old, incoming)

    assert {t["name"] for t in merged["targets"]} == {"APP_DB", "KYC"}
    assert next(t for t in merged["targets"] if t["name"] == "KYC")["app_pool_name"] == "P"


def test_merge_drops_a_target_removed_from_the_incoming_list():
    """A settings form always resends the whole array, so omitting a target from `incoming` is
    how a target gets deleted — merge must not resurrect it from the old profile."""
    old = {"targets": [
        {"name": "APP_DB", "type": "database", "enabled": True},
        {"name": "KYC", "type": "iis", "enabled": True},
    ]}
    incoming = {"targets": [{"name": "APP_DB", "type": "database", "enabled": True}]}

    merged = merge_deployment_profile(old, incoming)

    assert {t["name"] for t in merged["targets"]} == {"APP_DB"}


def test_merge_never_resurrects_a_previous_types_fields_when_a_target_changes_type():
    """Regression test for the 2026-09-25 incident: a human changed a target's Tipo from "iis" to
    "database" in Settings (the form correctly stops sending app_pool_name/physical_path/
    publish_dir once that happens) — every save kept bringing those stale IIS fields back from
    the old stored record, because merge used to deep-merge each target field-by-field instead of
    taking the new one wholesale. Only connection_string may ever be pulled from the old record."""
    old = {"targets": [{
        "name": "Teste", "type": "iis", "enabled": True,
        "app_pool_name": "KYC", "physical_path": "C:/APP/WEB/KYC",
        "publish_dir": "C:/APP/BUILDS", "file_backup_dir": "C:/APP/BKP",
    }]}
    incoming = {"targets": [{
        "name": "Teste", "type": "database", "enabled": True,
        "connection_string": "mssql+pyodbc://sa:Real@host/APP_LEGACY_PH", "backup_dir": "C:/APP/BKP",
    }]}

    merged = merge_deployment_profile(old, incoming)

    assert merged["targets"][0] == {
        "name": "Teste", "type": "database", "enabled": True,
        "connection_string": "mssql+pyodbc://sa:Real@host/APP_LEGACY_PH", "backup_dir": "C:/APP/BKP",
    }


def test_merge_adds_new_top_level_keys_not_present_in_the_old_profile():
    merged = merge_deployment_profile({"targets": []}, {"build_command": "dotnet build"})

    assert merged["targets"] == []
    assert merged["build_command"] == "dotnet build"
