"""Settings panel backend surface: GET /api/settings (global, read-only, secrets redacted) and
PATCH /api/projects/{slug}/settings (per-project, the only three Project fields with a dynamic
write path today — mentor mode, repository_path, github_repo).
"""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from psycortex.application.demand_service import ensure_project
from psycortex.main import app


def _client() -> TestClient:
    return TestClient(app)


def _unique_slug(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def test_get_platform_settings_never_returns_secret_values(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-super-secret-value")
    monkeypatch.setenv("AUTH_PASSWORD", "also-secret")
    from psycortex.config import get_settings

    get_settings.cache_clear()
    try:
        # Setting a real AUTH_PASSWORD activates BasicAuthMiddleware for real (see
        # interface/auth.py) — this test wants that side effect (proves auth.enabled reports
        # True without leaking the password itself), so it must authenticate like any other
        # caller would once a password is actually configured.
        response = _client().get("/api/settings", auth=("admin", "also-secret"))
        assert response.status_code == 200
        body = response.json()

        assert body["ai"]["anthropic_api_key_configured"] is True
        assert body["auth"]["enabled"] is True

        raw_text = response.text
        assert "sk-super-secret-value" not in raw_text
        assert "also-secret" not in raw_text
        assert "auth_password" not in raw_text
        assert "anthropic_api_key" not in body["ai"]
    finally:
        get_settings.cache_clear()


def test_get_platform_settings_reports_ai_and_committee_config():
    response = _client().get("/api/settings")
    assert response.status_code == 200
    body = response.json()

    assert body["ai"]["provider"] in ("anthropic", "openai")
    assert "model_tiers" in body["ai"]
    assert isinstance(body["committee"]["round_cap"], int)
    assert isinstance(body["audit"]["batch_poll_timeout_seconds"], (int, float))


def test_patch_project_settings_updates_only_fields_sent():
    slug = _unique_slug("settings-tenant")
    project = ensure_project(slug)
    client = _client()

    first = client.patch(f"/api/projects/{slug}/settings", json={"mentor_review_mode_enabled": True})
    assert first.status_code == 200
    assert first.json()["mentor_review_mode_enabled"] is True
    assert first.json()["repository_path"] is None

    second = client.patch(f"/api/projects/{slug}/settings", json={"repository_path": "/some/repo"})
    assert second.status_code == 200
    # mentor_review_mode_enabled was not mentioned this time — must stay True, not reset.
    assert second.json()["mentor_review_mode_enabled"] is True
    assert second.json()["repository_path"] == "/some/repo"

    third = client.patch(f"/api/projects/{slug}/settings", json={"repository_path": None})
    assert third.status_code == 200
    assert third.json()["repository_path"] is None

    assert project.slug == slug  # sanity: fixture project really is the one patched


def test_patch_project_settings_404_for_unknown_project():
    response = _client().patch("/api/projects/does-not-exist/settings", json={"mentor_review_mode_enabled": True})
    assert response.status_code == 404


def test_patch_specialist_concurrency_round_trips_and_defaults_to_two():
    """Plano de Saneamento M10 (2026-10-10) — see domain/entities.py:Project.specialist_concurrency."""
    slug = _unique_slug("concurrency-tenant")
    ensure_project(slug)
    client = _client()

    created = client.get("/api/projects").json()
    [project_json] = [p for p in created if p["slug"] == slug]
    assert project_json["specialist_concurrency"] == 2  # default, matches the entity's own default

    patched = client.patch(f"/api/projects/{slug}/settings", json={"specialist_concurrency": 4})
    assert patched.status_code == 200
    assert patched.json()["specialist_concurrency"] == 4


def test_patch_specialist_concurrency_rejects_out_of_range_values():
    slug = _unique_slug("concurrency-bounds-tenant")
    ensure_project(slug)
    client = _client()

    too_low = client.patch(f"/api/projects/{slug}/settings", json={"specialist_concurrency": 0})
    assert too_low.status_code == 422

    too_high = client.patch(f"/api/projects/{slug}/settings", json={"specialist_concurrency": 9})
    assert too_high.status_code == 422
