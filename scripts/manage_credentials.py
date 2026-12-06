"""Manage encrypted credentials in the `credenciais` table (infrastructure/db/models.py:
CredentialModel, encrypted at rest via infrastructure/security/dpapi.py — Windows DPAPI, no
master key stored anywhere). See docs/decisions/0022-credential-storage-dpapi-encrypted-database.md.

A credential stored here overrides the matching .env value the next time the app starts
(psycortex.config.get_settings()) — .env remains the fallback for any key with no row here.

Usage:
    .venv/Scripts/python.exe scripts/manage_credentials.py list
    .venv/Scripts/python.exe scripts/manage_credentials.py set ANTHROPIC_API_KEY --value sk-ant-...
    .venv/Scripts/python.exe scripts/manage_credentials.py get ANTHROPIC_API_KEY --show
    .venv/Scripts/python.exe scripts/manage_credentials.py delete ANTHROPIC_API_KEY
    .venv/Scripts/python.exe scripts/manage_credentials.py migrate-from-env --scrub-env

Valid keys: ANTHROPIC_API_KEY, OPENAI_API_KEY, NEO4J_PASSWORD, GITHUB_TOKEN, AUTH_PASSWORD
(infrastructure/security/credential_store.py:CREDENTIAL_SETTINGS_FIELDS).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.security.credential_store import (
    CREDENTIAL_SETTINGS_FIELDS,
    delete_credential,
    get_credential,
    list_credentials,
    set_credential,
)

_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def _parse_env_file(path: Path) -> dict[str, str]:
    """Minimal KEY=VALUE parser (no python-dotenv dependency) — good enough for this project's
    flat, unquoted .env style (see .env.example)."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        values[key.strip()] = value.strip()
    return values


def cmd_list(_args: argparse.Namespace) -> None:
    with session_scope() as session:
        rows = list_credentials(session)
    if not rows:
        print("No credentials stored in the database yet.")
        return
    print(f"{'KEY':<20} {'UPDATED_AT (UTC)':<26}")
    for row in rows:
        print(f"{row.key:<20} {row.updated_at.isoformat():<26}")


def cmd_set(args: argparse.Namespace) -> None:
    if args.key not in CREDENTIAL_SETTINGS_FIELDS:
        print(f"Unknown key '{args.key}'. Valid keys: {', '.join(CREDENTIAL_SETTINGS_FIELDS)}", file=sys.stderr)
        raise SystemExit(1)
    with session_scope() as session:
        set_credential(session, args.key, args.value)
    print(f"Stored '{args.key}' (encrypted).")


def cmd_get(args: argparse.Namespace) -> None:
    with session_scope() as session:
        value = get_credential(session, args.key)
    if value is None:
        print(f"'{args.key}' has no row in the database (falls back to .env at runtime).")
        return
    if args.show:
        print(value)
    else:
        masked = value[:4] + "..." + value[-2:] if len(value) > 8 else "***"
        print(f"'{args.key}' is set (masked: {masked}). Pass --show to print the full value.")


def cmd_delete(args: argparse.Namespace) -> None:
    with session_scope() as session:
        deleted = delete_credential(session, args.key)
    print(f"Deleted '{args.key}'." if deleted else f"'{args.key}' had no row to delete.")


def cmd_migrate_from_env(args: argparse.Namespace) -> None:
    env_values = _parse_env_file(_ENV_PATH)
    migrated: list[str] = []
    with session_scope() as session:
        for key in CREDENTIAL_SETTINGS_FIELDS:
            value = env_values.get(key, "")
            if not value:
                continue
            set_credential(session, key, value)
            migrated.append(key)

    if not migrated:
        print("No known credential keys found with a non-empty value in .env — nothing migrated.")
        return
    print(f"Migrated {len(migrated)} credential(s) into the encrypted database: {', '.join(migrated)}")

    # Verify round-trip before touching .env — never proceed to scrub on an unverified write.
    with session_scope() as session:
        for key in migrated:
            if get_credential(session, key) != env_values[key]:
                print(f"Round-trip verification FAILED for '{key}' — .env left untouched.", file=sys.stderr)
                raise SystemExit(1)
    print("Round-trip verification OK for all migrated credentials.")

    if args.scrub_env:
        _scrub_env_file(_ENV_PATH, migrated)
        print(f".env updated: blanked out {', '.join(migrated)} (values now live only in the encrypted DB).")
    else:
        print("Re-run with --scrub-env to blank these values out of .env now that they're in the DB.")


_SCRUB_MARKER = "# Credentials below with an empty value now live encrypted in the DB (see scripts/manage_credentials.py)."


def _scrub_env_file(path: Path, keys: list[str]) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if "=" in stripped and not stripped.startswith("#"):
            key = stripped.partition("=")[0].strip()
            if key in keys:
                out.append(f"{key}=")
                continue
        out.append(line)
    if _SCRUB_MARKER not in out:
        out.insert(0, _SCRUB_MARKER)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List stored credential keys (no values).")
    p_list.set_defaults(func=cmd_list)

    p_set = sub.add_parser("set", help="Encrypt and store/update one credential.")
    p_set.add_argument("key")
    p_set.add_argument("--value", required=True)
    p_set.set_defaults(func=cmd_set)

    p_get = sub.add_parser("get", help="Check whether a credential is stored (masked by default).")
    p_get.add_argument("key")
    p_get.add_argument("--show", action="store_true", help="Print the full decrypted value.")
    p_get.set_defaults(func=cmd_get)

    p_delete = sub.add_parser("delete", help="Remove one credential (falls back to .env after).")
    p_delete.add_argument("key")
    p_delete.set_defaults(func=cmd_delete)

    p_migrate = sub.add_parser("migrate-from-env", help="Copy known credential keys from .env into the DB.")
    p_migrate.add_argument("--scrub-env", action="store_true", help="Blank the migrated values out of .env after a verified write.")
    p_migrate.set_defaults(func=cmd_migrate_from_env)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
