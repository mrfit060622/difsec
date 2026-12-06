"""ADR-0028: correction demands. A new demand linked to an earlier one, carrying that demand's
committee findings as context and the diff of the fix as the code under review — the original
demand is never modified.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from psycortex.application.correction_service import build_origin_context
from psycortex.domain.entities import CommitteeDecision, Demand
from psycortex.domain.enums import CommitteeVerdict
from psycortex.main import app
from tests.integration.test_code_review_api import FakeAIProvider, _commit_file, _prepare_repo_and_project

pytestmark = pytest.mark.skipif(subprocess.run(["git", "--version"], capture_output=True).returncode != 0, reason="git not available")

SLUG = "default"


def _start_review(client: TestClient) -> int:
    started = client.post(f"/api/projects/{SLUG}/code-reviews", json={"base_ref": "main", "head_ref": "feature-x"})
    assert started.status_code == 201
    return started.json()["demand_id"]


def _trace(client: TestClient, demand_id: int) -> dict:
    return client.get(f"/api/projects/{SLUG}/demands/{demand_id}/trace").json()


def test_git_correction_links_origin_carries_findings_and_reviews_only_the_fix(tmp_path: Path, monkeypatch):
    _prepare_repo_and_project(tmp_path, SLUG)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())
    client = TestClient(app)
    origin_id = _start_review(client)
    origin = _trace(client, origin_id)["demand"]
    assert origin["analyzed_commit"]  # recorded so a correction has a default base

    repo = tmp_path / "repo"
    _commit_file(repo, "app.py", "def add(a, b):\n    # fix rounding\n    return round(a + b, 2)\n", "apply review fix")

    response = client.post(f"/api/projects/{SLUG}/demands/{origin_id}/corrections", json={"head_ref": "feature-x"})

    assert response.status_code == 201
    assert response.json()["origin_demand_id"] == origin_id
    correction_id = response.json()["demand_id"]

    trace = _trace(client, correction_id)
    correction = trace["demand"]
    assert correction["origin_demand_id"] == origin_id
    assert correction["title"].startswith(f"Correção #{origin_id}")
    assert correction["analyzed_commit"] != origin["analyzed_commit"]
    description = correction["description"]
    assert "revisão de código via git diff" in description.lower()  # keeps the guaranteed committee roster
    assert "round(a + b, 2)" in description  # the fix...
    assert "+    # fix rounding" not in description  # ...and not the change that was already reviewed
    # The prior committee opinion informs the analysis but never routing — it lives in
    # origin_context, not description (ADR-0029), so it must never leak into the latter either.
    origin_context = correction["origin_context"]
    assert f"Demanda de correção da demanda #{origin_id}" in origin_context
    assert "Parecer anterior do Comitê Técnico" in origin_context
    assert "Demanda de correção da demanda" not in description
    assert "Parecer anterior do Comitê Técnico" not in description
    assert trace["origin_demand"]["id"] == origin_id

    origin_trace = _trace(client, origin_id)
    assert [c["id"] for c in origin_trace["correction_demands"]] == [correction_id]
    assert origin_trace["demand"]["description"] == origin["description"]  # origin untouched
    assert origin_trace["demand"]["status"] == origin["status"]


def test_git_correction_accepts_explicit_base_ref(tmp_path: Path, monkeypatch):
    _prepare_repo_and_project(tmp_path, SLUG)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())
    client = TestClient(app)
    origin_id = _start_review(client)

    response = client.post(f"/api/projects/{SLUG}/demands/{origin_id}/corrections", json={"head_ref": "feature-x", "base_ref": "main"})

    assert response.status_code == 201
    assert "fix rounding" in _trace(client, response.json()["demand_id"])["demand"]["description"]


def test_pasted_correction_links_origin_and_keeps_note(tmp_path: Path, monkeypatch):
    _prepare_repo_and_project(tmp_path, SLUG)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())
    client = TestClient(app)
    origin_id = _start_review(client)

    response = client.post(
        f"/api/projects/{SLUG}/demands/{origin_id}/corrections",
        json={"before_code": "x = 1\n", "after_code": "x = 2\n", "file_path": "app/x.py", "note": "Ajustei o valor."},
    )

    assert response.status_code == 201
    correction = _trace(client, response.json()["demand_id"])["demand"]
    assert correction["origin_demand_id"] == origin_id
    assert correction["consult_repository"] is False
    assert "Ajustei o valor." in correction["description"]
    assert "revisão de código via diff colado manualmente" in correction["description"].lower()
    assert f"Demanda de correção da demanda #{origin_id}" in correction["origin_context"]
    assert "Demanda de correção da demanda" not in correction["description"]


def test_correction_rejects_ambiguous_or_empty_input(tmp_path: Path, monkeypatch):
    _prepare_repo_and_project(tmp_path, SLUG)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())
    client = TestClient(app)
    origin_id = _start_review(client)
    url = f"/api/projects/{SLUG}/demands/{origin_id}/corrections"

    assert client.post(url, json={}).status_code == 400
    assert client.post(url, json={"head_ref": "feature-x", "before_code": "a", "after_code": "b"}).status_code == 400


def test_git_correction_of_pasted_origin_requires_base_ref(monkeypatch):
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())
    client = TestClient(app)
    created = client.post(
        "/api/demands",
        json={"project_slug": SLUG, "title": "Revisar", "description": "d", "consult_repository": False, "before_code": "a\n", "after_code": "b\n", "file_path": "app/a.py"},
    )
    origin_id = created.json()["demand_id"]

    response = client.post(f"/api/projects/{SLUG}/demands/{origin_id}/corrections", json={"head_ref": "feature-x"})

    assert response.status_code == 400
    assert "base_ref" in response.json()["detail"]


def test_correction_404_for_unknown_demand_and_409_for_demand_without_final_analysis():
    client = TestClient(app)
    assert client.post(f"/api/projects/{SLUG}/demands/999999/corrections", json={"head_ref": "x"}).status_code == 404

    from psycortex.application.demand_service import create_demand

    pending = create_demand(SLUG, "sem analise", "d")
    assert client.post(f"/api/projects/{SLUG}/demands/{pending.id}/corrections", json={"head_ref": "x"}).status_code == 409


def test_build_origin_context_lists_findings_and_caps_long_lists():
    origin = Demand(id=7, project_id=1, title="Revisão de código: feature-x → main", description="d")
    decision = CommitteeDecision(
        id=1, pipeline_run_id=1, round_number=1, change_types=[], participating_specialist_ids=[], individual_verdicts=[],
        consolidated_verdict=CommitteeVerdict.NECESSITA_AJUSTES, summary="Resumo do parecer.",
        risks=["SQL injection no filtro"], recommendations=[f"rec {i}" for i in range(15)],
        rejected_by="Ana", rejection_justification="Risco alto.",
    )

    context = build_origin_context(origin, decision)

    assert "#7" in context and "Resumo do parecer." in context and "SQL injection no filtro" in context
    assert "- rec 9" in context and "- rec 10" not in context
    assert "+5 item(ns) omitido(s)" in context
    assert "reprovada por Ana" in context


def test_build_origin_context_includes_business_notes_when_present():
    """ADR-0031: a human-authored business note on the origin demand must carry over into a
    correction's context, same as the committee findings — the whole point is that the business
    rule survives the handoff to a future correction."""
    origin = Demand(
        id=7, project_id=1, title="Faixas de Renda", description="d",
        business_notes="Por regra de negócio, o apontamento cobre pessoa principal e relacionado.",
    )
    decision = CommitteeDecision(
        id=1, pipeline_run_id=1, round_number=1, change_types=[], participating_specialist_ids=[], individual_verdicts=[],
        consolidated_verdict=CommitteeVerdict.NECESSITA_AJUSTES, summary="Resumo do parecer.",
    )

    context = build_origin_context(origin, decision)

    assert "Por regra de negócio, o apontamento cobre pessoa principal e relacionado." in context
    assert "Observação de negócio" in context


def test_build_origin_context_omits_business_notes_section_when_absent():
    origin = Demand(id=7, project_id=1, title="Faixas de Renda", description="d")
    decision = CommitteeDecision(
        id=1, pipeline_run_id=1, round_number=1, change_types=[], participating_specialist_ids=[], individual_verdicts=[],
        consolidated_verdict=CommitteeVerdict.NECESSITA_AJUSTES, summary="Resumo do parecer.",
    )

    context = build_origin_context(origin, decision)

    assert "Observação de negócio" not in context
