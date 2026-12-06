"""interface/security_headers.py — every response the app returns, success or error, carries
the baseline security header set.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from psycortex.main import app


def test_every_response_carries_the_baseline_security_headers():
    response = TestClient(app).get("/api/projects")

    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert "Content-Security-Policy" in response.headers
    assert "Strict-Transport-Security" in response.headers


def test_a_404_response_still_carries_the_security_headers():
    response = TestClient(app).get("/api/does-not-exist")

    assert response.status_code == 404
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_content_security_policy_allows_only_the_one_cdn_the_dashboard_actually_uses():
    response = TestClient(app).get("/api/projects")

    csp = response.headers["Content-Security-Policy"]
    assert "cdn.jsdelivr.net" in csp
    assert "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]
