"""Módulo Scanner de Segredos: an on-demand, whole-repository sweep for content-level secrets —
no LLM call, no cost, runs in seconds. Mirrors audit_service.py's shape (a synchronous
start_secret_scan so an HTTP caller gets an id back immediately, plus a run_secret_scan
background-task entry point that does the actual filesystem work) since both are proactive,
repository-wide, independent of any Demand — this one just never calls an AI provider.
"""

from __future__ import annotations

import logging

from psycortex.application.code_access_log_service import log_code_access
from psycortex.container import get_repository_provider, get_repository_source
from psycortex.domain.entities import SecretScanFinding, SecretScanRun
from psycortex.domain.enums import CodeAccessSource, StageStatus
from psycortex.infrastructure.context.secret_repository_scanner import scan_repository_for_secrets

logger = logging.getLogger(__name__)


def start_secret_scan(project_slug: str) -> SecretScanRun:
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
        if project is None:
            raise ValueError(f"Projeto desconhecido: '{project_slug}'. Rode scripts/seed_project.py primeiro.")
        return repos.secret_scans.create_run(SecretScanRun(id=None, project_id=project.id))


def run_secret_scan(scan_run_id: int) -> None:
    """Never modifies any file in the target repository — it only reads (via
    secret_repository_scanner.scan_repository_for_secrets) and writes SecretScanFinding rows.
    Same "stays PENDING until a real terminal outcome" contract as audit_service.run_audit."""
    repository_source = get_repository_source()

    with get_repository_provider() as repos:
        scans = repos.secret_scans
        projects = repos.projects

        run = scans.get_run(scan_run_id)
        if run is None:
            return
        project = projects.get_by_id(run.project_id)

        repository_path = repository_source.fetch_local_path(project)
        if repository_path is None:
            scans.finish_run(run.id, str(StageStatus.FAILED), error="Nenhum repositório configurado ou repositório inacessível. Não há nada para escanear.")
            repos.commit()
            return

        try:
            result = scan_repository_for_secrets(repository_path)

            findings_count = 0
            for file_finding in result.findings:
                for match in file_finding.matches:
                    scans.create_finding(
                        SecretScanFinding(
                            id=None, scan_run_id=run.id, file_path=file_finding.file_path,
                            line_number=match.line_number, pattern_name=match.pattern_name,
                        )
                    )
                    findings_count += 1

            scans.finish_run(run.id, str(StageStatus.COMPLETED), files_scanned=result.files_scanned, findings_count=findings_count)
            repos.commit()
            log_code_access(
                project.id, CodeAccessSource.SECRET_SCAN, str(repository_path), result.files_scanned,
                detail=f"Scanner de segredos #{scan_run_id}",
            )
        except Exception as exc:  # noqa: BLE001 — persisted as a failed run, not raised further
            logger.exception("Secret scan run %s failed for project %s", scan_run_id, project.slug)
            repos.rollback()
            scans.finish_run(run.id, str(StageStatus.FAILED), error=str(exc))
            repos.commit()


def list_secret_scan_runs(project_slug: str) -> list[SecretScanRun]:
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
        if project is None:
            return []
        return repos.secret_scans.list_runs_for_project(project.id)


def get_secret_scan_run_detail(run_id: int, project_id: int) -> dict | None:
    """`project_id` required, not optional — same ADR-0010 convention as get_audit_run_detail: a
    run that exists but belongs to a different project must read as not-found to a caller scoped
    to `project_id`."""
    with get_repository_provider() as repos:
        run = repos.secret_scans.get_run(run_id)
        if run is None or run.project_id != project_id:
            return None
        findings = repos.secret_scans.list_findings_for_run(run_id)
        findings.sort(key=lambda f: (f.file_path, f.line_number))
        return {"run": run, "findings": findings}
