"""SQL Server native BACKUP/RESTORE for the target application's own database — a separate
database from PsyCortex's own (Project.deployment_profile["database"]["connection_string"] is
never psycortex's own DATABASE_URL). Uses SQL Server's own BACKUP DATABASE/RESTORE DATABASE
statements (not a file copy of .mdf/.ldf, which requires the engine to be stopped) — the
standard, supported way to get a restorable snapshot of a live database and to put one back.

Deliberately a fresh, autocommit connection per call, never psycortex's own SessionLocal/engine —
BACKUP/RESTORE cannot run inside an ordinary transaction, and this always targets a different
database than the one psycortex itself is running on.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pyodbc
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

# backup_database/restore_database run their real BACKUP/RESTORE statements on a raw DBAPI
# cursor (see _exec_and_drain), not through SQLAlchemy's Connection.execute() — which normally
# wraps every driver exception in a SQLAlchemyError subclass. Bypassing that layer means a raw
# pyodbc.Error (a bad backup_dir, a permission error, ...) is no longer wrapped and must be
# caught explicitly, or it propagates uncaught out of a background deploy task.
# UnicodeDecodeError: run_migration_scripts reads real files off disk (see _read_sql_file_text) —
# an encoding this doesn't handle must fail cleanly the same way, not crash the deploy silently.
_DB_OP_EXCEPTIONS = (SQLAlchemyError, pyodbc.Error, RuntimeError, OSError, UnicodeDecodeError)

# T-SQL has no parameter placeholder for an identifier (BACKUP/RESTORE/ALTER DATABASE take a
# database *name*, not a value) — :path below is parametrized because it's a value, but db_name
# is necessarily interpolated into the statement text via an f-string. It comes from the
# deployment profile's own connection string (operator-configured, not attacker input), but a
# malformed or tampered value could still break out of the `[...]` bracket quoting (e.g. a name
# containing `]` or `;`) and run arbitrary SQL. Every call site below rejects anything that
# isn't a plain SQL Server identifier before it ever reaches a query.
_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9_.$]+$")


@dataclass
class DbOpResult:
    success: bool
    detail: str
    error: str | None = None
    backup_path: str | None = None


def _database_name(connection_string: str) -> str | None:
    try:
        name = make_url(connection_string).database
    except Exception:  # noqa: BLE001 — an unparseable string is a config error, not a crash
        return None
    if not name or not _SAFE_IDENTIFIER.match(name):
        return None
    return name


def _exec_and_drain(cursor, sql: str, params: tuple = ()) -> None:
    """Runs `sql` on a raw DBAPI cursor and consumes every trailing result set before returning.

    Real incident (2026-09-25): BACKUP DATABASE / RESTORE DATABASE WITH ... COMPRESSION emit
    informational result sets over TDS while they run (e.g. "Processed N pages..."). Running them
    through SQLAlchemy's `Connection.execute()` and letting the connection close right after
    (the normal `with engine.connect() as conn:` pattern used everywhere else in this file)
    leaves those result sets undrained — pyodbc/SQL Server then treats the connection teardown as
    an attention/cancel signal and aborts the backup or restore *before it finishes writing to
    disk*, with no exception raised anywhere: `cursor.execute()` returns normally, rowcount is
    -1, and the caller has no way to tell the operation never actually completed. Confirmed by
    direct reproduction against a real SQL Server instance: the exact same statement, run through
    `Connection.execute()`, silently produced a zero-byte/nonexistent backup file every time;
    running it via this raw-cursor-plus-nextset()-drain pattern produced a real, restorable
    ~500KB file every time. This is why backup_database/restore_database bypass the ORM/Core
    layer for their actual BACKUP/RESTORE statements instead of using `conn.execute(text(...))`
    like the rest of this module.
    """
    if params:
        cursor.execute(sql, params)
    else:
        cursor.execute(sql)
    while cursor.nextset():
        pass
    # SQL Server can emit a real error/warning as a TDS message without pyodbc raising for it
    # (severity too low, or surfaced only once a later nextset() drains it) — cursor.messages
    # accumulates every one seen so far. Swallowing these was itself a bug: a caller whose
    # BACKUP/RESTORE silently didn't happen had no way to see *why*, only that it didn't.
    if cursor.messages:
        raise RuntimeError("; ".join(str(m) for m in cursor.messages))


def backup_database(connection_string: str, backup_dir: str, label: str) -> DbOpResult:
    db_name = _database_name(connection_string)
    if not db_name:
        return DbOpResult(success=False, detail="", error="Não foi possível determinar o nome do banco a partir da connection string configurada.")

    # Real incident (2026-09-25): an empty/missing backup_dir doesn't fail — `Path("") / name`
    # silently becomes just `name`, a bare relative filename with no directory component at all.
    # SQL Server (a *different process*, with its own working directory — its own default backup
    # path, not this Python process's cwd) then resolves that relative path against *its* default
    # backup folder and writes the backup there successfully; meanwhile the postcondition check
    # below looks for the file relative to *this* process's cwd, finds nothing, and reports a
    # confusing "no error, but the file wasn't created" — when the backup actually succeeded, just
    # not where anyone configured or expected. A relative (non-absolute) backup_dir has the exact
    # same cross-process ambiguity, so both are rejected here, loudly, before anything runs.
    if not backup_dir or not backup_dir.strip() or not Path(backup_dir).is_absolute():
        return DbOpResult(
            success=False, detail="",
            error="Diretório de backup do banco não configurado (ou não é um caminho absoluto) para este alvo — "
            "defina um caminho absoluto (ex.: C:\\APP\\BKP) em Configurações antes de implantar.",
        )

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    backup_path = str(Path(backup_dir) / f"{label}-{db_name}-{stamp}.bak")

    try:
        Path(backup_dir).mkdir(parents=True, exist_ok=True)
        engine = create_engine(connection_string, isolation_level="AUTOCOMMIT")
        raw = engine.raw_connection()
        try:
            cursor = raw.cursor()
            try:
                _exec_and_drain(cursor, f"BACKUP DATABASE [{db_name}] TO DISK = ? WITH INIT, COMPRESSION", (backup_path,))
            finally:
                cursor.close()
        finally:
            raw.close()
        engine.dispose()
    except _DB_OP_EXCEPTIONS as exc:
        return DbOpResult(success=False, detail="", error=str(exc))

    if not Path(backup_path).is_file():
        return DbOpResult(success=False, detail="", error=f"BACKUP DATABASE não relatou erro, mas '{backup_path}' não foi criado.")

    return DbOpResult(success=True, detail=f"Backup de '{db_name}' salvo em '{backup_path}'.", backup_path=backup_path)


def restore_database(connection_string: str, backup_path: str) -> DbOpResult:
    db_name = _database_name(connection_string)
    if not db_name:
        return DbOpResult(success=False, detail="", error="Não foi possível determinar o nome do banco a partir da connection string configurada.")
    if not Path(backup_path).is_file():
        return DbOpResult(success=False, detail="", error=f"Arquivo de backup '{backup_path}' não encontrado.")

    try:
        # RESTORE requires no other active connections — force single-user mode first, then
        # multi-user again once the restore has landed, regardless of outcome.
        #
        # Real incident (2026-09-25): the control connection that issues these statements must
        # never be logged into the target database itself. `ALTER DATABASE [x] SET SINGLE_USER
        # WITH ROLLBACK IMMEDIATE` forcibly disconnects every session connected to `x` — issuing
        # it from a connection whose own current database *is* `x` leaves that connection (and
        # the pyodbc client waiting on it) hung indefinitely, with the SQL Server session sitting
        # idle ("sleeping") and no exception ever raised; reproduced directly against a real SQL
        # Server instance. `master` always exists and is never a deploy target, so it's always
        # safe to log into for this — the target database name still only ever appears inside
        # the bracket-quoted, identifier-validated SQL text, never as the connection's own
        # default database.
        control_url = make_url(connection_string).set(database="master")
        engine = create_engine(control_url, isolation_level="AUTOCOMMIT")
        raw = engine.raw_connection()
        try:
            cursor = raw.cursor()
            try:
                _exec_and_drain(cursor, f"ALTER DATABASE [{db_name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE")
                try:
                    _exec_and_drain(cursor, f"RESTORE DATABASE [{db_name}] FROM DISK = ? WITH REPLACE", (backup_path,))
                finally:
                    _exec_and_drain(cursor, f"ALTER DATABASE [{db_name}] SET MULTI_USER")
            finally:
                cursor.close()
        finally:
            raw.close()
        engine.dispose()
    except _DB_OP_EXCEPTIONS as exc:
        return DbOpResult(success=False, detail="", error=str(exc))

    return DbOpResult(success=True, detail=f"'{db_name}' restaurado a partir de '{backup_path}'.")


def test_connection(connection_string: str) -> DbOpResult:
    """A cheap, read-only `SELECT 1` — never BACKUP/RESTORE, never touches disk or takes a lock.
    Meant to be called from Settings before a human saves a database target's connection string
    at all, so a typo or an unreachable server is caught immediately rather than surfacing for
    the first time during a real deploy's backup_database step."""
    db_name = _database_name(connection_string)
    if not db_name:
        return DbOpResult(success=False, detail="", error="Não foi possível determinar o nome do banco a partir da connection string.")

    try:
        engine = create_engine(connection_string, isolation_level="AUTOCOMMIT")
        raw = engine.raw_connection()
        try:
            cursor = raw.cursor()
            try:
                cursor.execute("SELECT 1")
                cursor.fetchall()
            finally:
                cursor.close()
        finally:
            raw.close()
        engine.dispose()
    except _DB_OP_EXCEPTIONS as exc:
        return DbOpResult(success=False, detail="", error=str(exc))

    return DbOpResult(success=True, detail=f"Conectado com sucesso ao banco '{db_name}'.")


_GO_SEPARATOR = re.compile(r"(?im)^\s*GO\s*$")


def _sqlstate_class(message: tuple) -> str:
    """pyodbc's cursor.messages entries look like `('[01000] (0)', '...text...')` — the class is
    the first two digits inside the brackets. ODBC class '01' is "warning" (this is how a plain
    T-SQL `PRINT` surfaces — confirmed empirically: `PRINT 'x'` alone populates cursor.messages
    with exactly a '01000' entry, with no error and no exception); every other class is a real
    error/exception condition."""
    if not message or not isinstance(message[0], str):
        return ""
    match = re.match(r"\[(\d{2})", message[0])
    return match.group(1) if match else ""


def _read_sql_file_text(path: Path) -> str:
    """Real incident (2026-09-25): SQL Server Management Studio's own "Generate Script..." —
    the standard way anyone produces a script like this — saves as UTF-16 LE with a BOM by
    default, not UTF-8. Reading it as UTF-8 doesn't misread the text, it raises a
    UnicodeDecodeError immediately on the BOM byte itself (0xFF isn't valid UTF-8 at all) —
    which, uncaught, crashed the whole deploy's background task before it ever opened a
    database connection, leaving the run stuck in "running" forever with zero indication why.
    Detects the standard BOMs (UTF-16 LE/BE, UTF-8) and falls back to UTF-8 for a script that
    has none.
    """
    # Unlike "utf-8-sig", the explicit "utf-16-le"/"utf-16-be" codecs do NOT strip a leading BOM
    # on their own — decoding straight through would leave a literal U+FEFF character at the very
    # start of the first batch, which SQL Server would then choke on as invalid T-SQL. The BOM
    # bytes must be sliced off before decoding.
    raw = path.read_bytes()
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le")
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    return raw.decode("utf-8")


def run_migration_scripts(connection_string: str, scripts_dir: str) -> DbOpResult:
    """Runs every `.sql` file in `scripts_dir`, in filename-sorted order — the directory-based
    alternative to a hand-typed `migration_command` shell string for the common case: a human
    already has the reviewed script(s) on disk (see docs/decisions, the deployment module's
    migration-scripts ADR) and just wants them applied through the connection already configured
    for this target, without writing a shell command whose own credentials aren't protected the
    way connection_string is (migration_command is never redacted).

    Splits each file on standalone "GO" lines — sqlcmd/SSMS's own batch separator, not valid
    T-SQL, that a script written for those tools assumes — since one cursor.execute() can't run
    multiple GO-separated batches; each batch is drained independently, same reasoning as
    backup_database/restore_database's _exec_and_drain, but filtering to *only* fail on a real
    error-class message: a script legitimately using PRINT (a common progress/logging idiom in
    migration scripts) must never be treated as a failure just because it said something.
    """
    db_name = _database_name(connection_string)
    if not db_name:
        return DbOpResult(success=False, detail="", error="Não foi possível determinar o nome do banco a partir da connection string configurada.")

    if not scripts_dir or not scripts_dir.strip() or not Path(scripts_dir).is_absolute():
        return DbOpResult(
            success=False, detail="",
            error="Diretório de scripts de migração não configurado (ou não é um caminho absoluto) para este alvo.",
        )
    dir_path = Path(scripts_dir)
    if not dir_path.is_dir():
        return DbOpResult(success=False, detail="", error=f"Diretório de scripts de migração '{scripts_dir}' não existe.")

    sql_files = sorted(dir_path.glob("*.sql"))
    if not sql_files:
        return DbOpResult(success=False, detail="", error=f"Nenhum arquivo .sql encontrado em '{scripts_dir}'.")

    ran: list[str] = []
    try:
        engine = create_engine(connection_string, isolation_level="AUTOCOMMIT")
        raw = engine.raw_connection()
        try:
            cursor = raw.cursor()
            try:
                for sql_file in sql_files:
                    text = _read_sql_file_text(sql_file)
                    for batch in _GO_SEPARATOR.split(text):
                        batch = batch.strip()
                        if not batch:
                            continue
                        cursor.execute(batch)
                        while cursor.nextset():
                            pass
                        real_errors = [m for m in cursor.messages if _sqlstate_class(m) != "01"]
                        if real_errors:
                            raise RuntimeError("; ".join(str(m) for m in real_errors))
                    ran.append(sql_file.name)
            finally:
                cursor.close()
        finally:
            raw.close()
        engine.dispose()
    except _DB_OP_EXCEPTIONS as exc:
        detail = f"Scripts aplicados antes da falha: {', '.join(ran)}." if ran else ""
        return DbOpResult(success=False, detail=detail, error=str(exc))

    return DbOpResult(success=True, detail=f"Scripts aplicados: {', '.join(ran)}.")


def run_migration_command(command: str, cwd: str) -> DbOpResult:
    """Delegates to process_ops.run_command — a DB migration is typically a CLI tool
    (`dotnet ef database update`, a `.sql` script through sqlcmd, etc.), not a single T-SQL
    statement psycortex could run directly, so this stays a configured shell command like the
    build step rather than growing its own mini-DSL."""
    from psycortex.infrastructure.deploy.process_ops import run_command

    result = run_command(command, cwd=Path(cwd) if cwd else Path("."))
    if not result.success:
        return DbOpResult(success=False, detail=result.stdout, error=result.error or result.stderr)
    return DbOpResult(success=True, detail=result.stdout)
