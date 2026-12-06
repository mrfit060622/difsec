"""The root suite never touches the real database.

The engine in psycortex/infrastructure/db/base.py is built from .env, which on this machine points
at production. Every test that needs a database builds a throwaway SQLite and patches its own
provider; anything that slips past those patches lands on this guard and fails the test instead
of reaching production (PLANO-DIFSEC E6, 2026-10-24: a test missing one patch tried to write
difsec.ExecucaoReview there — refused by the schema, nothing written).
"""

from __future__ import annotations

import os

# PLANO-DIFSEC E6: no test process ever starts the Azure DevOps PR polling thread.
os.environ["PR_POLLING_THREAD"] = "false"

import pytest  # noqa: E402

from psycortex.infrastructure.db import base, repository_provider  # noqa: E402


class RealDatabaseRefused(RuntimeError):
    pass


def _refuse(*args, **kwargs):
    raise RealDatabaseRefused("um teste tentou abrir sessão no banco real (.env); use um SQLite descartável")


@pytest.fixture(autouse=True)
def _never_the_real_database(monkeypatch):
    monkeypatch.setattr(base, "SessionLocal", _refuse)
    monkeypatch.setattr(repository_provider, "SessionLocal", _refuse)
