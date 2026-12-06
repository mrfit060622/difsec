"""POST /api/projects/{slug}/code-reviews end to end: real local git repo (branch vs branch) ->
demand created from the diff -> full pipeline -> Committee roster always includes
code-reviewer/security-engineer/chief-architect for a git_diff_review demand, even though
routing is very likely to also pick one of them as "implementer" (the diff's own content
matching their trigger_keywords) — see committee_service.convene_roster's ignore_self_review.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from psycortex.application.demand_service import ensure_project
from psycortex.domain.entities import SpecialistDefinition
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlProjectRepository
from psycortex.main import app

pytestmark = pytest.mark.skipif(subprocess.run(["git", "--version"], capture_output=True).returncode != 0, reason="git not available")

VERDICT = """```json
{"status": "aprovado_com_recomendacoes", "findings": "OK", "risks": "Nenhum risco crítico.", "recommendations": "Nenhuma.", "justification": "Diff pequeno e seguro."}
```"""

IMPLEMENTER_RESPONSE = """```json
{"analysis": "Revisão realizada.", "components_researched": [], "decision_candidate": null}
```"""


class FakeAIProvider:
    def complete(self, request: CompletionRequest) -> CompletionResult:
        text = VERDICT if "Technical Committee" in request.system_prompt else IMPLEMENTER_RESPONSE
        return CompletionResult(text=text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def _init_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)


def _commit_file(repo: Path, name: str, content: str, message: str) -> None:
    (repo / name).write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", message], cwd=repo, check=True)


def _prepare_repo_and_project(tmp_path: Path, slug: str):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _commit_file(repo, "app.py", "def add(a, b):\n    return a + b\n", "initial")
    subprocess.run(["git", "branch", "-M", "main"], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", "-b", "feature-x"], cwd=repo, check=True)
    _commit_file(repo, "app.py", "def add(a, b):\n    # fix rounding\n    return a + b\n", "fix rounding")

    project = ensure_project(slug)
    with session_scope() as session:
        projects = SqlProjectRepository(session)
        projects.update_repository_path(project.id, str(repo))
        for key, role in [
            ("code-reviewer", "Code Reviewer"),
            ("security-engineer", "Security Engineer"),
            ("chief-architect", "Chief Architect"),
        ]:
            projects.upsert_specialist(
                SpecialistDefinition(
                    id=None, project_id=project.id, key=key, role=role,
                    system_prompt_body="x", is_committee_eligible=True,
                    always_include_in_committee_for=[],
                )
            )
    return project


def test_git_diff_review_creates_demand_and_convenes_full_committee_roster(tmp_path: Path, monkeypatch):
    # Must be "default": committee_convocation.yaml (real file on disk, projects/default/) is
    # what actually defines the git_diff_review change_type this test exercises — a synthetic
    # project slug has no such file (config_loader.load_committee_convocation has no fallback),
    # so convene_roster would always see an empty change_type_config. Re-upserting these 3
    # specialists onto the shared "default" test project is the same established pattern every
    # other integration test in this suite already uses (test_api_audits.py,
    # test_pipeline_orchestrator.py, ...) — real persona content doesn't matter here since
    # FakeAIProvider never actually reads system_prompt_body.
    slug = "default"
    _prepare_repo_and_project(tmp_path, slug)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())

    client = TestClient(app)

    started = client.post(f"/api/projects/{slug}/code-reviews", json={"base_ref": "main", "head_ref": "feature-x"})
    assert started.status_code == 201
    demand_id = started.json()["demand_id"]

    trace = client.get(f"/api/projects/{slug}/demands/{demand_id}/trace").json()
    assert trace["demand"]["title"].startswith("Revisão de código:")
    assert "revisão de código via git diff" in trace["demand"]["description"].lower()
    assert "fix rounding" in trace["demand"]["description"] or "def add" in trace["demand"]["description"]
    # aprovado_com_recomendacoes still carries a recommendation, so it stops for a human decision
    # instead of auto-completing (ADR-0026) — this test's own point (the roster) is unaffected.
    assert trace["demand"]["status"] == "needs_human_review"

    [decision] = trace["committee_decisions"]
    roster_keys = {v["specialist_key"] for v in decision["individual_verdicts"]}
    # >= rather than == : "default" is a shared test-session project other test modules also
    # upsert specialists/run demands against, so an unrelated change_type coincidentally matching
    # too is possible — what this test actually guards is that these 3 are never missing.
    assert {"code-reviewer", "security-engineer", "chief-architect"} <= roster_keys


def test_git_diff_review_redacts_a_content_level_secret_from_the_demand_description(tmp_path: Path, monkeypatch):
    """secret_scanner.py's content-level redaction, exercised end to end: a secret hardcoded
    inside an ordinary file (never excluded by sensitive_file_patterns.yaml's filename check)
    must never reach the persisted demand description — the real value the Committee's prompts
    are built from."""
    slug = "default"
    repo = tmp_path / "repo"
    _init_repo(repo)
    _commit_file(repo, "config.py", "DEBUG = True\n", "initial")
    subprocess.run(["git", "branch", "-M", "main"], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", "-b", "feature-x"], cwd=repo, check=True)
    _commit_file(repo, "config.py", "DEBUG = True\nAWS_KEY = 'AKIAABCDEFGHIJKLMNOP'\n", "add aws key")

    project = ensure_project(slug)
    with session_scope() as session:
        projects = SqlProjectRepository(session)
        projects.update_repository_path(project.id, str(repo))
        for key, role in [
            ("code-reviewer", "Code Reviewer"),
            ("security-engineer", "Security Engineer"),
            ("chief-architect", "Chief Architect"),
        ]:
            projects.upsert_specialist(
                SpecialistDefinition(
                    id=None, project_id=project.id, key=key, role=role,
                    system_prompt_body="x", is_committee_eligible=True,
                    always_include_in_committee_for=[],
                )
            )
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())

    client = TestClient(app)
    started = client.post(f"/api/projects/{slug}/code-reviews", json={"base_ref": "main", "head_ref": "feature-x"})
    assert started.status_code == 201
    demand_id = started.json()["demand_id"]

    trace = client.get(f"/api/projects/{slug}/demands/{demand_id}/trace").json()
    description = trace["demand"]["description"]
    assert "AKIAABCDEFGHIJKLMNOP" not in description
    assert "segredo" in description.lower() or "redigido" in description.lower()


def test_git_diff_review_logs_a_git_diff_review_code_access_entry(tmp_path: Path, monkeypatch):
    slug = "default"
    _prepare_repo_and_project(tmp_path, slug)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())

    client = TestClient(app)
    started = client.post(f"/api/projects/{slug}/code-reviews", json={"base_ref": "main", "head_ref": "feature-x"})
    assert started.status_code == 201
    demand_id = started.json()["demand_id"]

    # The demand this creates still has consult_repository=True by default, so the pipeline's own
    # specialist_execution stage also logs a separate context_engine entry against the same
    # demand_id — filter by source, not just demand_id, since more than one entry can share it.
    log = client.get(f"/api/projects/{slug}/code-access-log").json()
    entry = next(e for e in log if e["demand_id"] == demand_id and e["source"] == "git_diff_review")
    assert entry["files_touched_count"] >= 1


def test_git_diff_review_infers_work_item_id_from_branch_name_when_field_left_blank(tmp_path: Path, monkeypatch):
    """Real incident (demanda #25, 2026-10-07): a manual git-diff review submitted with no
    work_item_ids never gets its committee opinion attached anywhere. This project's branch
    naming convention encodes the ticket number in the branch itself — confirm the route fills
    Demand.external_reference from it when the human left the field blank."""
    slug = "default"
    repo = tmp_path / "repo"
    _init_repo(repo)
    _commit_file(repo, "app.py", "def add(a, b):\n    return a + b\n", "initial")
    subprocess.run(["git", "branch", "-M", "main"], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", "-b", "feature/dev2/R35896"], cwd=repo, check=True)
    _commit_file(repo, "app.py", "def add(a, b):\n    # fix rounding\n    return a + b\n", "fix rounding")

    project = ensure_project(slug)
    with session_scope() as session:
        projects = SqlProjectRepository(session)
        projects.update_repository_path(project.id, str(repo))
        for key, role in [
            ("code-reviewer", "Code Reviewer"),
            ("security-engineer", "Security Engineer"),
            ("chief-architect", "Chief Architect"),
        ]:
            projects.upsert_specialist(
                SpecialistDefinition(
                    id=None, project_id=project.id, key=key, role=role,
                    system_prompt_body="x", is_committee_eligible=True,
                    always_include_in_committee_for=[],
                )
            )
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())

    client = TestClient(app)
    started = client.post(
        f"/api/projects/{slug}/code-reviews", json={"base_ref": "main", "head_ref": "feature/dev2/R35896"}
    )
    assert started.status_code == 201
    demand_id = started.json()["demand_id"]

    from psycortex.infrastructure.db.repositories import SqlDemandRepository

    with session_scope() as session:
        persisted = SqlDemandRepository(session).get(demand_id)

    assert persisted.external_reference == {
        "system": "azure_devops", "work_item_ids": [35896], "inferred_from_branch_name": True,
    }


def test_git_diff_review_requires_repository_path_configured():
    slug = "code-review-tenant-no-repo"
    ensure_project(slug)

    response = TestClient(app).post(f"/api/projects/{slug}/code-reviews", json={"base_ref": "main", "head_ref": "feature-x"})

    assert response.status_code == 400


def test_git_diff_review_404s_for_unknown_project():
    response = TestClient(app).post("/api/projects/does-not-exist/code-reviews", json={"base_ref": "main", "head_ref": "x"})
    assert response.status_code == 404


def test_search_branches_finds_a_matching_branch_name(tmp_path: Path):
    slug = "default"
    _prepare_repo_and_project(tmp_path, slug)

    response = TestClient(app).get(f"/api/projects/{slug}/code-reviews/branches?q=feature")

    assert response.status_code == 200
    assert response.json() == ["feature-x"]


def test_search_branches_returns_empty_list_for_a_blank_or_unmatched_query(tmp_path: Path):
    slug = "default"
    _prepare_repo_and_project(tmp_path, slug)

    assert TestClient(app).get(f"/api/projects/{slug}/code-reviews/branches").json() == []
    assert TestClient(app).get(f"/api/projects/{slug}/code-reviews/branches?q=no-such-ticket").json() == []


def test_search_branches_400s_without_a_configured_repository():
    slug = "code-review-tenant-no-repo-for-search"
    ensure_project(slug)

    response = TestClient(app).get(f"/api/projects/{slug}/code-reviews/branches?q=feature")

    assert response.status_code == 400


def test_git_diff_review_refuses_a_comparison_with_an_absurd_number_of_changed_files(tmp_path: Path):
    """Real incident (2026-10-06): comparing a feature branch against the wrong base_ref (branches
    with no meaningful shared history) produced 6800+ "changed" files and a demand description
    around 817,000 characters — most specialists then failed outright with 500s from the Claude
    Bridge (prompt far too large). This must be refused up front, before any specialist runs."""
    slug = "default"
    _prepare_repo_and_project(tmp_path, slug)

    # 501 new files on a branch off "main" — same count of changed files the real incident saw
    # (6800+), just scaled down enough to keep the test fast; the guard-rail only cares about the
    # count, not why it's large.
    with session_scope() as session:
        project = SqlProjectRepository(session).get_by_slug(slug)
    import subprocess as _subprocess

    repo_path = Path(project.repository_path)
    _subprocess.run(["git", "checkout", "-q", "-b", "many-files-branch", "main"], cwd=repo_path, check=True)
    for i in range(501):
        (repo_path / f"generated_{i}.txt").write_text("x", encoding="utf-8")
    _subprocess.run(["git", "add", "."], cwd=repo_path, check=True)
    _subprocess.run(["git", "commit", "-q", "-m", "many files"], cwd=repo_path, check=True)

    response = TestClient(app).post(
        f"/api/projects/{slug}/code-reviews", json={"base_ref": "main", "head_ref": "many-files-branch"}
    )

    assert response.status_code == 400
    assert "501 arquivos" in response.json()["detail"]
    assert "base_ref" in response.json()["detail"]
