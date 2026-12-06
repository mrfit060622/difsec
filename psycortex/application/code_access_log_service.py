"""Log de auditoria das pesquisas em código-fonte: a best-effort, non-fatal record of every real
repository-read event, for traceability — see domain/entities.py:CodeAccessLogEntry. Instrumented
at the four points that actually touch a repository's files:
  1. application/pipeline_orchestrator.py:_run_specialist_execution_stage (Context Engine)
  2. application/code_review_service.py:submit_git_diff_review
  3. application/audit_service.py:run_audit (file_sampler)
  4. application/secret_scan_service.py:run_secret_scan

Never on the pasted-diff review path (submit_pasted_diff_review) — that flow never reads a
repository at all, only text the analyst pasted directly.

Same "non-essential dependency must never block the real operation" contract as every other
best-effort hook in this codebase (Módulo 15's analyze_committee_patterns, Modo Mentor's
generate_review_for_demand): a failure to log must never fail the audit/scan/review it's
describing.
"""

from __future__ import annotations

import logging

from psycortex.container import get_repository_provider
from psycortex.domain.entities import CodeAccessLogEntry
from psycortex.domain.enums import CodeAccessSource

logger = logging.getLogger(__name__)


def log_code_access(
    project_id: int, source: CodeAccessSource, repository_path: str | None, files_touched_count: int,
    demand_id: int | None = None, detail: str | None = None,
) -> None:
    try:
        with get_repository_provider() as repos:
            repos.code_access_log.log(
                CodeAccessLogEntry(
                    id=None, project_id=project_id, source=source, repository_path=repository_path,
                    files_touched_count=files_touched_count, demand_id=demand_id, detail=detail,
                )
            )
    except Exception:  # noqa: BLE001 — logging a code-access event must never fail the real operation it describes
        logger.exception("project=%s failed to record code-access log entry (source=%s) — non-fatal", project_id, source)


def list_code_access_log(project_id: int) -> list[CodeAccessLogEntry]:
    with get_repository_provider() as repos:
        return repos.code_access_log.list_for_project(project_id)
