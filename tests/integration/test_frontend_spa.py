"""main.py's `/` mount for the built React SPA (frontend/dist). Registered last, after /api,
/legacy (the old server-rendered dashboard) and /static, so it only ever catches what nothing
else claimed — and it must not exist at all (never fail startup) when frontend/dist hasn't been
built yet.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

import psycortex.main as main


def test_root_serves_the_built_index_html(tmp_path: Path, monkeypatch):
    (tmp_path / "index.html").write_text("<html>fake spa shell</html>", encoding="utf-8")
    monkeypatch.setattr(main, "_FRONTEND_DIST_DIR", tmp_path)

    client = TestClient(main.create_app())
    response = client.get("/")

    assert response.status_code == 200
    assert "fake spa shell" in response.text


def test_unknown_client_side_route_falls_back_to_index_html(tmp_path: Path, monkeypatch):
    """A hard refresh on a React Router path like /p/default/demands has no matching file on
    disk — must still serve the SPA shell, not 404, so the client-side router can take over."""
    (tmp_path / "index.html").write_text("<html>fake spa shell</html>", encoding="utf-8")
    monkeypatch.setattr(main, "_FRONTEND_DIST_DIR", tmp_path)

    client = TestClient(main.create_app())
    response = client.get("/p/default/demands")

    assert response.status_code == 200
    assert "fake spa shell" in response.text


def test_real_static_assets_are_served_as_is_not_the_fallback(tmp_path: Path, monkeypatch):
    (tmp_path / "index.html").write_text("<html>fake spa shell</html>", encoding="utf-8")
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    (assets_dir / "app.js").write_text("console.log('hi');", encoding="utf-8")
    monkeypatch.setattr(main, "_FRONTEND_DIST_DIR", tmp_path)

    client = TestClient(main.create_app())
    response = client.get("/assets/app.js")

    assert response.status_code == 200
    assert "console.log" in response.text


def test_api_and_legacy_dashboard_routes_are_not_shadowed_by_the_spa_mount(tmp_path: Path, monkeypatch):
    (tmp_path / "index.html").write_text("<html>fake spa shell</html>", encoding="utf-8")
    monkeypatch.setattr(main, "_FRONTEND_DIST_DIR", tmp_path)

    client = TestClient(main.create_app())

    assert client.get("/api/projects").status_code == 200
    assert "fake spa shell" not in client.get("/legacy").text


def test_unmatched_api_path_still_404s_instead_of_faking_a_200(tmp_path: Path, monkeypatch):
    """Regression: a mistyped/removed API endpoint matches no earlier route either, so it also
    reaches this Mount ("/") — must not be rewritten into a fake 200 index.html, or a genuinely
    broken endpoint would look like a valid response."""
    (tmp_path / "index.html").write_text("<html>fake spa shell</html>", encoding="utf-8")
    monkeypatch.setattr(main, "_FRONTEND_DIST_DIR", tmp_path)

    client = TestClient(main.create_app())
    response = client.get("/api/does-not-exist")

    assert response.status_code == 404
    assert "fake spa shell" not in response.text


def test_missing_frontend_build_does_not_break_startup_and_root_404s(tmp_path: Path, monkeypatch):
    """No `npm run build` run yet (e.g. a fresh backend-only dev setup) must never fail to
    start — same 'not-yet-provisioned dependency never blocks' contract as Graphiti in _lifespan."""
    monkeypatch.setattr(main, "_FRONTEND_DIST_DIR", tmp_path / "does-not-exist")

    client = TestClient(main.create_app())

    assert client.get("/").status_code == 404
    assert client.get("/api/projects").status_code == 200
    assert client.get("/legacy").status_code == 200
