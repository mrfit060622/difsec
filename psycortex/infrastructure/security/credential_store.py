"""Read/write access to the `credenciais` table (infrastructure/db/models.py:CredentialModel),
encrypted at rest via dpapi.py.

`load_credential_overlay` is deliberately raw SQL over a throwaway engine/connection instead of
going through infrastructure/db/base.py's ORM Session: db.base imports psycortex.config at
module load time to build its engine (`engine = make_engine()`), and config.get_settings() is
where this overlay is consumed — routing this through db.base would make config -> credential_
store -> db.base -> config a real import cycle. A short-lived connection here (used once, at
process startup, before get_settings()'s @lru_cache caches the result) costs nothing that
matters and keeps config.py's "single seam" contract intact.

For the same reason, `infrastructure.db.models` is imported lazily inside each function below
that needs `CredentialModel` (set/get/delete/list_credentials — the write/admin path used by
scripts/manage_credentials.py, never by config.get_settings()) rather than at module level: a
module-level import here would make plain `import credential_store` pull in db.models ->
db.base -> config -> (get_settings()'s deferred import of) credential_store again, before this
module has finished defining CREDENTIAL_SETTINGS_FIELDS.

CREDENTIAL_SETTINGS_FIELDS is the only place the DB key name <-> Settings field name mapping is
defined — scripts/manage_credentials.py and config.py both import it from here.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from psycortex.infrastructure.security import dpapi

if TYPE_CHECKING:
    from psycortex.infrastructure.db.models import CredentialModel

# DB key (as stored in `credenciais.chave`) -> psycortex.config.Settings field name.
CREDENTIAL_SETTINGS_FIELDS: dict[str, str] = {
    "ANTHROPIC_API_KEY": "anthropic_api_key",
    "OPENAI_API_KEY": "openai_api_key",
    "NEO4J_PASSWORD": "neo4j_password",
    "GITHUB_TOKEN": "github_token",
    "AZURE_DEVOPS_WEBHOOK_SECRET": "azure_devops_webhook_secret",
    "AUTH_PASSWORD": "auth_password",
}


# PLANO-DIFSEC E6, task 7: the Azure DevOps token is never stored in the database, not even
# encrypted — it lives only in the service's environment (.env / NSSM), outside code and DB. Not
# in CREDENTIAL_SETTINGS_FIELDS (so the overlay never reads it from the DB) and refused here.
NEVER_IN_DATABASE = frozenset({"AZURE_DEVOPS_PAT"})


def load_credential_overlay(database_url: str) -> dict[str, str]:
    """DB key -> decrypted plaintext, for every row present in `credenciais`. Degrades to {} on
    any failure (table doesn't exist yet, DB unreachable, a row that fails to decrypt) — same
    "missing config means no override" contract as infrastructure/config_loader.py, since this
    runs before migrations are guaranteed to have been applied."""
    try:
        engine = create_engine(database_url)
        try:
            with engine.connect() as conn:
                rows = conn.execute(text("SELECT chave, valor_criptografado FROM credenciais")).fetchall()
        finally:
            engine.dispose()
    except Exception:
        return {}

    overlay: dict[str, str] = {}
    for key, encrypted_value in rows:
        try:
            overlay[key] = dpapi.decrypt(bytes(encrypted_value)).decode("utf-8")
        except Exception:
            continue
    return overlay


def set_credential(session: Session, key: str, value: str) -> None:
    """Encrypts and upserts one credential row. Caller owns the session/transaction (same
    convention as infrastructure/db/repositories.py)."""
    from psycortex.infrastructure.db.models import CredentialModel

    if key in NEVER_IN_DATABASE:
        raise ValueError(f"{key} não pode ser gravado no banco (PLANO-DIFSEC E6): configure-o no ambiente do serviço (.env).")
    row = session.query(CredentialModel).filter_by(key=key).one_or_none()
    encrypted = dpapi.encrypt(value.encode("utf-8"))
    if row is None:
        session.add(CredentialModel(key=key, encrypted_value=encrypted))
    else:
        row.encrypted_value = encrypted
        row.updated_at = datetime.now(timezone.utc)


def get_credential(session: Session, key: str) -> str | None:
    from psycortex.infrastructure.db.models import CredentialModel

    row = session.query(CredentialModel).filter_by(key=key).one_or_none()
    if row is None:
        return None
    return dpapi.decrypt(bytes(row.encrypted_value)).decode("utf-8")


def delete_credential(session: Session, key: str) -> bool:
    from psycortex.infrastructure.db.models import CredentialModel

    row = session.query(CredentialModel).filter_by(key=key).one_or_none()
    if row is None:
        return False
    session.delete(row)
    return True


def list_credentials(session: Session) -> list["CredentialModel"]:
    from psycortex.infrastructure.db.models import CredentialModel

    return list(session.query(CredentialModel).order_by(CredentialModel.key).all())
