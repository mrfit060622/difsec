"""Módulo Scanner de Segredos: HTTP surface for on-demand secret scans — every route lives under
/api/projects/{slug}/secret-scans, same tenant-scoping shape as test_api_audits.py.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from psycortex.application.demand_service import ensure_project
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlProjectRepository
from psycortex.main import app


def test_start_list_and_get_secret_scan_run(tmp_path: Path):
    slug = f"secret-scan-api-{uuid.uuid4().hex[:8]}"
    (tmp_path / "config.py").write_text("AWS_KEY = 'AKIAABCDEFGHIJKLMNOP'\n", encoding="utf-8")
    project = ensure_project(slug)
    with session_scope() as session:
        SqlProjectRepository(session).update_repository_path(project.id, str(tmp_path))

    client = TestClient(app)

    created = client.post(f"/api/projects/{slug}/secret-scans")
    assert created.status_code == 201
    run_id = created.json()["scan_run_id"]
    assert created.json()["status"] == "pending"

    listed = client.get(f"/api/projects/{slug}/secret-scans")
    assert listed.status_code == 200
    assert any(r["id"] == run_id for r in listed.json())

    detail = client.get(f"/api/projects/{slug}/secret-scans/{run_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["run"]["status"] == "completed"
    assert len(body["findings"]) == 1
    assert body["findings"][0]["pattern_name"] == "aws_access_key_id"
    assert body["findings"][0]["file_path"] == "config.py"


def test_unknown_project_returns_404_on_every_route():
    client = TestClient(app)

    assert client.post("/api/projects/does-not-exist/secret-scans").status_code == 404
    assert client.get("/api/projects/does-not-exist/secret-scans").status_code == 404
    assert client.get("/api/projects/does-not-exist/secret-scans/1").status_code == 404


def test_secret_scan_run_is_not_visible_from_a_different_project():
    slug = f"secret-scan-tenant-a-{uuid.uuid4().hex[:8]}"
    other_slug = f"secret-scan-tenant-b-{uuid.uuid4().hex[:8]}"
    ensure_project(slug)
    ensure_project(other_slug)

    client = TestClient(app)

    created = client.post(f"/api/projects/{slug}/secret-scans")
    assert created.status_code == 201
    run_id = created.json()["scan_run_id"]

    cross_tenant = client.get(f"/api/projects/{other_slug}/secret-scans/{run_id}")
    assert cross_tenant.status_code == 404
