"""Shared by routes_settings.py (global DATABASE_URL/NEO4J_URI) and the deployment module's
project-facing serialization (deployment_profile.database.connection_string) — anywhere a
connection string might legally embed credentials and is about to leave the process via an API
response.
"""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit


def redact_url_credentials(url: str) -> str:
    """Strips any user:password@ component from a connection string before it's ever returned —
    a connection string can legally embed credentials (e.g. postgres://user:pass@host/db), even
    though this deployment's own SQL Server connection uses Windows Integrated Auth and carries
    none. Never assume the format in use elsewhere is credential-free."""
    if not url:
        return url
    try:
        parts = urlsplit(url)
    except ValueError:
        return "(unparseable)"
    if not parts.username and not parts.password:
        return url
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    user_part = f"{parts.username}@" if parts.username else ""
    netloc = f"{user_part}{host}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
