"""Plano de Saneamento M6 (2026-10-10): aggregated record of the non-fatal failures this codebase
swallows on purpose ("a non-essential dependency must never block the real operation it's
describing") — see domain/entities.py:SystemWarningEntry for which sites actually call this and
which ones already have a more specific record elsewhere.

Same "non-essential dependency must never block the real operation" contract as every other
best-effort hook in this codebase (code_access_log_service.log_code_access, Módulo 15's
analyze_committee_patterns, Modo Mentor's generate_review_for_demand): recording a warning must
never itself raise into the caller it's describing a failure for.
"""

from __future__ import annotations

import logging

from psycortex.container import get_repository_provider
from psycortex.domain.entities import SystemWarningEntry

logger = logging.getLogger(__name__)


def record_system_warning(source: str, message: str, *, project_id: int | None = None, demand_id: int | None = None) -> None:
    try:
        with get_repository_provider() as repos:
            repos.system_warnings.record(
                SystemWarningEntry(id=None, source=source, message=message, project_id=project_id, demand_id=demand_id)
            )
    except Exception:  # noqa: BLE001 — recording a warning must never fail the operation it describes
        logger.exception("failed to record system warning (source=%s) — non-fatal", source)


def list_recent_system_warnings(limit: int = 200) -> list[SystemWarningEntry]:
    with get_repository_provider() as repos:
        return repos.system_warnings.list_recent(limit)
