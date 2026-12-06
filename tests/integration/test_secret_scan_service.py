"""Módulo Scanner de Segredos: secret_scan_service.run_secret_scan orchestrates an on-demand,
whole-repository, non-LLM sweep — no AI provider to mock here, unlike audit_service.py's
equivalent tests, since this module never calls one.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from psycortex.application.demand_service import ensure_project
from psycortex.application.secret_scan_service import get_secret_scan_run_detail, list_secret_scan_runs, run_secret_scan, start_secret_scan
from psycortex.domain.enums import StageStatus
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlProjectRepository, SqlSecretScanRepository


def test_run_secret_scan_finds_a_hardcoded_secret_without_touching_files(tmp_path: Path):
    secret_file = tmp_path / "config.py"
    original_content = "AWS_KEY = 'AKIAABCDEFGHIJKLMNOP'\n"
    secret_file.write_text(original_content, encoding="utf-8")

    slug = f"secret-scan-{uuid.uuid4().hex[:8]}"
    project = ensure_project(slug)
    with session_scope() as session:
        SqlProjectRepository(session).update_repository_path(project.id, str(tmp_path))

    run = start_secret_scan(slug)
    run_secret_scan(run.id)

    with session_scope() as session:
        scans = SqlSecretScanRepository(session)
        finished = scans.get_run(run.id)
        findings = scans.list_findings_for_run(run.id)

    assert finished.status == StageStatus.COMPLETED
    assert finished.files_scanned >= 1
    assert finished.findings_count == 1
    assert len(findings) == 1
    assert findings[0].file_path == "config.py"
    assert findings[0].pattern_name == "aws_access_key_id"
    assert findings[0].line_number == 1

    # Same done-criterion as the Auditor: a scan never modifies the repository it scans.
    assert secret_file.read_text(encoding="utf-8") == original_content


def test_run_secret_scan_fails_explicitly_when_repository_path_unconfigured():
    slug = f"secret-scan-unconfigured-{uuid.uuid4().hex[:8]}"
    project = ensure_project(slug)  # repository_path defaults to None

    run = start_secret_scan(slug)
    run_secret_scan(run.id)

    with session_scope() as session:
        finished = SqlSecretScanRepository(session).get_run(run.id)

    assert finished.status == StageStatus.FAILED
    assert finished.error


def test_run_secret_scan_completes_with_zero_findings_for_a_clean_repository(tmp_path: Path):
    (tmp_path / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    slug = f"secret-scan-clean-{uuid.uuid4().hex[:8]}"
    project = ensure_project(slug)
    with session_scope() as session:
        SqlProjectRepository(session).update_repository_path(project.id, str(tmp_path))

    run = start_secret_scan(slug)
    run_secret_scan(run.id)

    detail = get_secret_scan_run_detail(run.id, project.id)
    assert detail["run"].status == StageStatus.COMPLETED
    assert detail["run"].findings_count == 0
    assert detail["findings"] == []


def test_list_secret_scan_runs_returns_runs_for_the_project(tmp_path: Path):
    (tmp_path / "app.py").write_text("print('hi')\n", encoding="utf-8")
    slug = f"secret-scan-list-{uuid.uuid4().hex[:8]}"
    project = ensure_project(slug)
    with session_scope() as session:
        SqlProjectRepository(session).update_repository_path(project.id, str(tmp_path))

    run = start_secret_scan(slug)
    run_secret_scan(run.id)

    runs = list_secret_scan_runs(slug)
    assert any(r.id == run.id for r in runs)


def test_secret_scan_run_is_not_visible_from_a_different_project(tmp_path: Path):
    (tmp_path / "app.py").write_text("print('hi')\n", encoding="utf-8")
    slug = f"secret-scan-tenant-a-{uuid.uuid4().hex[:8]}"
    other_slug = f"secret-scan-tenant-b-{uuid.uuid4().hex[:8]}"
    project = ensure_project(slug)
    other_project = ensure_project(other_slug)
    with session_scope() as session:
        SqlProjectRepository(session).update_repository_path(project.id, str(tmp_path))

    run = start_secret_scan(slug)
    run_secret_scan(run.id)

    assert get_secret_scan_run_detail(run.id, other_project.id) is None
    assert get_secret_scan_run_detail(run.id, project.id) is not None
