"""infrastructure/deploy/db_ops.py — BACKUP/RESTORE/ALTER DATABASE necessarily interpolate the
database name into the statement text (T-SQL has no parameter placeholder for an identifier).
_database_name must reject anything that isn't a plain identifier before it ever reaches a query,
so a malformed or tampered connection string can't break out of the `[...]` bracket quoting.
"""

from __future__ import annotations

from pathlib import Path

import pyodbc

from psycortex.infrastructure.deploy.db_ops import backup_database, restore_database, run_migration_scripts
from psycortex.infrastructure.deploy.db_ops import test_connection as check_db_connection


_MALICIOUS_CONNECTION_STRING = "mssql+pyodbc://localhost/db];DROP TABLE x;--?driver=ODBC+Driver+17+for+SQL+Server"


def test_backup_database_rejects_a_database_name_that_could_break_out_of_bracket_quoting():
    result = backup_database(_MALICIOUS_CONNECTION_STRING, backup_dir="C:/tmp", label="test")

    assert result.success is False
    assert "Não foi possível determinar o nome do banco" in result.error


def test_restore_database_rejects_a_database_name_that_could_break_out_of_bracket_quoting(tmp_path):
    backup_file = tmp_path / "fake.bak"
    backup_file.write_text("not a real backup", encoding="utf-8")

    result = restore_database(_MALICIOUS_CONNECTION_STRING, str(backup_file))

    assert result.success is False
    assert "Não foi possível determinar o nome do banco" in result.error


def test_backup_database_accepts_an_ordinary_database_name(monkeypatch, tmp_path):
    """A normal identifier must still work — this is a rejection of unsafe input, not a blanket
    disable of the whole feature.

    Mocks the raw-DBAPI-cursor shape (raw_connection().cursor()), not Connection.execute() — see
    db_ops._exec_and_drain's docstring for why backup_database/restore_database go through a raw
    cursor with an explicit nextset() drain instead of the ORM/Core execute() the rest of this
    codebase uses: against a real SQL Server, letting the connection close before draining
    BACKUP/RESTORE's informational result sets silently aborts the operation before it finishes
    writing to disk, with no exception anywhere. backup_database now also verifies the backup
    file actually landed on disk (the same real-file check that caught the bug) — this fake
    cursor creates one, so that postcondition has something real to find."""
    calls: list[str] = []

    class FakeCursor:
        messages: list = []

        def execute(self, statement, params=None):
            calls.append(str(statement))
            if params:
                # params[0] is the backup path — simulate BACKUP DATABASE really writing it.
                Path(params[0]).write_bytes(b"fake backup content")

        def nextset(self):
            return False

        def close(self):
            pass

    class FakeRawConn:
        def cursor(self):
            return FakeCursor()

        def close(self):
            pass

    class FakeEngine:
        def raw_connection(self):
            return FakeRawConn()

        def dispose(self):
            pass

    monkeypatch.setattr("psycortex.infrastructure.deploy.db_ops.create_engine", lambda *a, **k: FakeEngine())

    result = backup_database(
        "mssql+pyodbc://localhost\\PH/psycortex?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes",
        backup_dir=str(tmp_path), label="test",
    )

    assert result.success is True
    assert calls  # the BACKUP DATABASE statement was actually issued
    assert "[psycortex]" in calls[0]


def test_backup_database_fails_if_the_file_never_actually_lands_on_disk(monkeypatch, tmp_path):
    """Regression test for the 2026-09-25 incident: BACKUP DATABASE can return without error yet
    never write the file (see _exec_and_drain's docstring) — backup_database must never report
    success in that case, since revert_deployment trusts backup_refs completely."""

    class FakeCursor:
        messages: list = []

        def execute(self, statement, params=None):
            pass  # deliberately never writes the file, simulating the undrained-result-set bug

        def nextset(self):
            return False

        def close(self):
            pass

    class FakeRawConn:
        def cursor(self):
            return FakeCursor()

        def close(self):
            pass

    class FakeEngine:
        def raw_connection(self):
            return FakeRawConn()

        def dispose(self):
            pass

    monkeypatch.setattr("psycortex.infrastructure.deploy.db_ops.create_engine", lambda *a, **k: FakeEngine())

    result = backup_database(
        "mssql+pyodbc://localhost\\PH/psycortex?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes",
        backup_dir=str(tmp_path), label="test",
    )

    assert result.success is False
    assert "não foi criado" in result.error.lower()


def test_restore_database_connects_to_master_not_the_target_database(monkeypatch, tmp_path):
    """Regression test for the 2026-09-25 incident: issuing ALTER DATABASE ... SET SINGLE_USER
    WITH ROLLBACK IMMEDIATE from a connection whose own current database *is* the target hangs
    that connection indefinitely (reproduced against a real SQL Server — see restore_database's
    docstring). The control connection restore_database opens must always be logged into
    `master`, regardless of what database the configured connection string points at."""
    backup_file = tmp_path / "fake.bak"
    backup_file.write_text("not a real backup", encoding="utf-8")
    seen_databases: list[str | None] = []

    class FakeCursor:
        messages: list = []

        def execute(self, statement, params=None):
            pass

        def nextset(self):
            return False

        def close(self):
            pass

    class FakeRawConn:
        def cursor(self):
            return FakeCursor()

        def close(self):
            pass

    class FakeEngine:
        def raw_connection(self):
            return FakeRawConn()

        def dispose(self):
            pass

    def fake_create_engine(url, **kwargs):
        seen_databases.append(url.database if hasattr(url, "database") else url)
        return FakeEngine()

    monkeypatch.setattr("psycortex.infrastructure.deploy.db_ops.create_engine", fake_create_engine)

    result = restore_database(
        "mssql+pyodbc://localhost\\PH/psycortex?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes",
        str(backup_file),
    )

    assert result.success is True
    assert seen_databases == ["master"]


def test_backup_database_surfaces_a_message_the_driver_recorded_without_raising(monkeypatch, tmp_path):
    """Regression test: SQL Server can leave a real error/warning in cursor.messages without
    pyodbc raising for it — silently ignoring that (the pre-fix behavior) meant a caller had no
    way to see why a backup didn't happen, only the generic "não foi criado" this test's sibling
    covers. That message must now reach the caller's error text."""

    class FakeCursor:
        messages = [("01000", "[Microsoft][ODBC Driver 17 for SQL Server][SQL Server]Disk is full.")]

        def execute(self, statement, params=None):
            pass  # never writes the file — the driver-recorded message is the real cause

        def nextset(self):
            return False

        def close(self):
            pass

    class FakeRawConn:
        def cursor(self):
            return FakeCursor()

        def close(self):
            pass

    class FakeEngine:
        def raw_connection(self):
            return FakeRawConn()

        def dispose(self):
            pass

    monkeypatch.setattr("psycortex.infrastructure.deploy.db_ops.create_engine", lambda *a, **k: FakeEngine())

    result = backup_database(
        "mssql+pyodbc://localhost\\PH/psycortex?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes",
        backup_dir=str(tmp_path), label="test",
    )

    assert result.success is False
    assert "Disk is full" in result.error


def test_backup_database_catches_a_raw_pyodbc_error_not_just_sqlalchemy_ones(monkeypatch, tmp_path):
    """Regression test: backup_database/restore_database run their real statement on a raw DBAPI
    cursor (see _exec_and_drain), not through SQLAlchemy's Connection.execute() — which normally
    wraps every driver exception in a SQLAlchemyError. A raw pyodbc.Error (a bad backup_dir, a
    permission error, ...) must still come back as a clean failed DbOpResult, not propagate
    uncaught out of a background deploy task."""

    class FakeCursor:
        messages: list = []

        def execute(self, statement, params=None):
            raise pyodbc.Error("42000", "Cannot open backup device. Operating system error 5(Access is denied.).")

        def nextset(self):
            return False

        def close(self):
            pass

    class FakeRawConn:
        def cursor(self):
            return FakeCursor()

        def close(self):
            pass

    class FakeEngine:
        def raw_connection(self):
            return FakeRawConn()

        def dispose(self):
            pass

    monkeypatch.setattr("psycortex.infrastructure.deploy.db_ops.create_engine", lambda *a, **k: FakeEngine())

    result = backup_database(
        "mssql+pyodbc://localhost\\PH/psycortex?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes",
        backup_dir=str(tmp_path), label="test",
    )

    assert result.success is False
    assert "Access is denied" in result.error


def test_backup_database_refuses_an_empty_backup_dir():
    """Regression test for the 2026-09-25 incident: an empty backup_dir doesn't fail visibly —
    the backup actually runs and succeeds, just against a bare relative filename that SQL Server
    (a different process, its own working directory) resolves into *its own* default backup
    folder, nowhere near where anyone configured or expected — surfacing only as a confusing
    "no error, but the file wasn't created" from this process's point of view."""
    result = backup_database("mssql+pyodbc://localhost\\PH/psycortex?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes", backup_dir="", label="test")

    assert result.success is False
    assert "diretório de backup" in result.error.lower()


def test_backup_database_refuses_a_relative_backup_dir():
    result = backup_database(
        "mssql+pyodbc://localhost\\PH/psycortex?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes",
        backup_dir="relative\\path", label="test",
    )

    assert result.success is False
    assert "diretório de backup" in result.error.lower()


def _fake_engine_for_migration_scripts(monkeypatch, messages_by_batch=None):
    """Wires create_engine so run_migration_scripts drives a FakeCursor whose .messages mimics
    real pyodbc: reset to [] at the start of each execute(), populated per-statement from
    `messages_by_batch` (keyed by the exact stripped batch text)."""
    messages_by_batch = messages_by_batch or {}
    executed: list[str] = []

    class FakeCursor:
        def __init__(self):
            self.messages: list = []

        def execute(self, statement, params=None):
            executed.append(statement)
            self.messages = messages_by_batch.get(statement, [])

        def nextset(self):
            return False

        def close(self):
            pass

    class FakeRawConn:
        def cursor(self):
            return FakeCursor()

        def close(self):
            pass

    class FakeEngine:
        def raw_connection(self):
            return FakeRawConn()

        def dispose(self):
            pass

    monkeypatch.setattr("psycortex.infrastructure.deploy.db_ops.create_engine", lambda *a, **k: FakeEngine())
    return executed


def test_run_migration_scripts_refuses_an_empty_or_relative_dir():
    conn = "mssql+pyodbc://localhost\\PH/psycortex?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes"

    assert run_migration_scripts(conn, "").success is False
    assert run_migration_scripts(conn, "relative\\dir").success is False


def test_run_migration_scripts_refuses_a_nonexistent_directory(tmp_path):
    conn = "mssql+pyodbc://localhost\\PH/psycortex?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes"

    result = run_migration_scripts(conn, str(tmp_path / "does-not-exist"))

    assert result.success is False
    assert "não existe" in result.error.lower()


def test_run_migration_scripts_refuses_a_directory_with_no_sql_files(tmp_path):
    conn = "mssql+pyodbc://localhost\\PH/psycortex?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes"

    result = run_migration_scripts(conn, str(tmp_path))

    assert result.success is False
    assert ".sql" in result.error.lower()


def test_run_migration_scripts_runs_files_in_sorted_order_split_on_go(monkeypatch, tmp_path):
    (tmp_path / "02_second.sql").write_text("UPDATE B SET x = 1\nGO\nUPDATE C SET y = 2", encoding="utf-8")
    (tmp_path / "01_first.sql").write_text("UPDATE A SET z = 1", encoding="utf-8")
    executed = _fake_engine_for_migration_scripts(monkeypatch)

    result = run_migration_scripts(
        "mssql+pyodbc://localhost\\PH/psycortex?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes",
        str(tmp_path),
    )

    assert result.success is True
    assert executed == ["UPDATE A SET z = 1", "UPDATE B SET x = 1", "UPDATE C SET y = 2"]
    assert "01_first.sql" in result.detail
    assert "02_second.sql" in result.detail


def test_run_migration_scripts_reads_a_real_ssms_generated_utf16_file(monkeypatch, tmp_path):
    """Regression test for the 2026-09-25 incident: SQL Server Management Studio's own "Generate
    Script..." feature — the standard way anyone produces a file like this — saves as UTF-16 LE
    with a BOM by default, not UTF-8. Reading it as UTF-8 doesn't misread the text, it raises
    UnicodeDecodeError immediately on the BOM byte, which (before this fix) was uncaught and
    silently killed the whole deploy's background task, leaving the run stuck in "running"
    forever with no indication why."""
    sql_path = tmp_path / "01_procedure.sql"
    text = "USE [APP_LEGACY_PH]\nGO\nALTER PROCEDURE dbo.X AS BEGIN SELECT 1 END"
    sql_path.write_bytes(b"\xff\xfe" + text.encode("utf-16-le"))
    executed = _fake_engine_for_migration_scripts(monkeypatch)

    result = run_migration_scripts(
        "mssql+pyodbc://localhost\\PH/psycortex?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes",
        str(tmp_path),
    )

    assert result.success is True
    assert executed == ["USE [APP_LEGACY_PH]", "ALTER PROCEDURE dbo.X AS BEGIN SELECT 1 END"]


def test_run_migration_scripts_a_print_statement_never_fails_the_script(monkeypatch, tmp_path):
    """Regression test: PRINT populates cursor.messages with a '01000' (warning-class) entry even
    on complete success (confirmed empirically against a real SQL Server) — a migration script
    that logs progress via PRINT must never be treated as failed just because it said something."""
    (tmp_path / "01_migration.sql").write_text("PRINT 'starting'\nGO\nUPDATE dbo.X SET y = 1", encoding="utf-8")
    executed = _fake_engine_for_migration_scripts(monkeypatch, messages_by_batch={
        "PRINT 'starting'": [("[01000] (0)", "[Microsoft][ODBC Driver 17 for SQL Server][SQL Server]starting")],
    })

    result = run_migration_scripts(
        "mssql+pyodbc://localhost\\PH/psycortex?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes",
        str(tmp_path),
    )

    assert result.success is True
    assert executed == ["PRINT 'starting'", "UPDATE dbo.X SET y = 1"]


def test_run_migration_scripts_a_real_error_message_fails_the_script(monkeypatch, tmp_path):
    (tmp_path / "01_migration.sql").write_text("UPDATE dbo.DoesNotExist SET y = 1", encoding="utf-8")
    _fake_engine_for_migration_scripts(monkeypatch, messages_by_batch={
        "UPDATE dbo.DoesNotExist SET y = 1": [("[42S02] (208)", "[Microsoft][ODBC Driver 17 for SQL Server][SQL Server]Invalid object name 'dbo.DoesNotExist'.")],
    })

    result = run_migration_scripts(
        "mssql+pyodbc://localhost\\PH/psycortex?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes",
        str(tmp_path),
    )

    assert result.success is False
    assert "Invalid object name" in result.error


def test_test_connection_rejects_a_database_name_that_could_break_out_of_bracket_quoting():
    result = check_db_connection(_MALICIOUS_CONNECTION_STRING)

    assert result.success is False
    assert "Não foi possível determinar o nome do banco" in result.error


def test_test_connection_succeeds_with_a_working_cursor(monkeypatch):
    calls: list[str] = []

    class FakeCursor:
        def execute(self, statement, params=None):
            calls.append(statement)

        def fetchall(self):
            return [(1,)]

        def close(self):
            pass

    class FakeRawConn:
        def cursor(self):
            return FakeCursor()

        def close(self):
            pass

    class FakeEngine:
        def raw_connection(self):
            return FakeRawConn()

        def dispose(self):
            pass

    monkeypatch.setattr("psycortex.infrastructure.deploy.db_ops.create_engine", lambda *a, **k: FakeEngine())

    result = check_db_connection("mssql+pyodbc://localhost\\PH/psycortex?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes")

    assert result.success is True
    assert calls == ["SELECT 1"]


def test_test_connection_reports_a_real_connection_failure(monkeypatch):
    class FakeCursor:
        def execute(self, statement, params=None):
            raise pyodbc.Error("08001", "Unable to connect: Adaptive Server is unavailable or does not exist.")

        def close(self):
            pass

    class FakeRawConn:
        def cursor(self):
            return FakeCursor()

        def close(self):
            pass

    class FakeEngine:
        def raw_connection(self):
            return FakeRawConn()

        def dispose(self):
            pass

    monkeypatch.setattr("psycortex.infrastructure.deploy.db_ops.create_engine", lambda *a, **k: FakeEngine())

    result = check_db_connection("mssql+pyodbc://unreachable-host/psycortex?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes")

    assert result.success is False
    assert "unavailable" in result.error.lower()

