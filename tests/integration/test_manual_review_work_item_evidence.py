"""POST /api/projects/{slug}/code-reviews with work_item_ids: the same "always needs human
review + evidence posted to the linked work item on approval" behavior the Azure DevOps PR
webhook gets (tests/integration/test_azure_devops_webhook.py), but reachable without that webhook
ever being configured — a human just types the work item id(s) into the existing manual
git-diff-review screen. No PR identity is ever supplied here, so the PR-comment/completion steps
must never be attempted.
"""

from __future__ import annotations

import subprocess

import pytest
from fastapi.testclient import TestClient

from psycortex.application.demand_service import approve_and_resume_demand
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlDemandRepository
from psycortex.main import app
from tests.integration.test_azure_devops_webhook import FakeAzureDevOpsClient, _with_temporary_github_repo
from tests.integration.test_code_review_api import _prepare_repo_and_project

pytestmark = pytest.mark.skipif(subprocess.run(["git", "--version"], capture_output=True).returncode != 0, reason="git not available")

SLUG = "default"

CLEAN_VERDICT = """```json
{"status": "aprovado", "findings": "Tudo certo.", "risks": "", "recommendations": "", "justification": "Diff trivial e seguro."}
```"""
IMPLEMENTER_RESPONSE = """```json
{"analysis": "Revisão realizada.", "components_researched": [], "decision_candidate": null}
```"""


class FakeAIProvider:
    def complete(self, request: CompletionRequest) -> CompletionResult:
        text = CLEAN_VERDICT if "Technical Committee" in request.system_prompt else IMPLEMENTER_RESPONSE
        return CompletionResult(text=text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def test_manual_review_with_work_item_ids_always_needs_human_review_even_for_a_clean_verdict(tmp_path, monkeypatch):
    _prepare_repo_and_project(tmp_path, SLUG)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())

    client = TestClient(app)
    response = client.post(
        f"/api/projects/{SLUG}/code-reviews", json={"base_ref": "main", "head_ref": "feature-x", "work_item_ids": [456, 789]}
    )
    assert response.status_code == 201
    demand_id = response.json()["demand_id"]

    with session_scope() as session:
        demand = SqlDemandRepository(session).get(demand_id)
    assert demand.status == "needs_human_review"  # never "completed", despite the clean verdict
    assert demand.external_reference == {
        "system": "azure_devops", "work_item_ids": [456, 789], "inferred_from_branch_name": False,
    }
    assert demand.external_reference_key is None  # no dedup key needed outside the webhook flow


def test_manual_review_without_work_item_ids_keeps_the_ordinary_auto_complete_behavior(tmp_path, monkeypatch):
    """Regression check: omitting work_item_ids (today's only pre-existing behavior) must be
    completely unaffected by this feature — a clean verdict still auto-completes."""
    _prepare_repo_and_project(tmp_path, SLUG)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())

    client = TestClient(app)
    response = client.post(f"/api/projects/{SLUG}/code-reviews", json={"base_ref": "main", "head_ref": "feature-x"})
    assert response.status_code == 201
    demand_id = response.json()["demand_id"]

    with session_scope() as session:
        demand = SqlDemandRepository(session).get(demand_id)
    assert demand.status == "completed"
    assert demand.external_reference is None


def test_approving_a_manual_review_posts_evidence_to_work_items_without_touching_any_pr(tmp_path, monkeypatch):
    _prepare_repo_and_project(tmp_path, SLUG)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())

    client = TestClient(app)
    response = client.post(
        f"/api/projects/{SLUG}/code-reviews", json={"base_ref": "main", "head_ref": "feature-x", "work_item_ids": [456]}
    )
    demand_id = response.json()["demand_id"]

    fake_client = FakeAzureDevOpsClient()
    monkeypatch.setattr("psycortex.application.azure_devops_integration_service.get_azure_devops_client", lambda: fake_client)
    # PLANO-DIFSEC E6: carrying out the human decision on Azure DevOps is switched on explicitly.
    monkeypatch.setattr("psycortex.application.azure_devops_integration_service.decision_execution_enabled", lambda: True)
    # post_approval_evidence needs an org/project to call Azure DevOps's REST API even just for
    # the work-item attachment — parsed from Project.github_repo (infrastructure/vcs/
    # azure_devops_url.py), same requirement the webhook-sourced flow already has.
    with _with_temporary_github_repo("https://dev.azure.com/acme-org/AcmeProject/_git/LegacyApp"):
        approve_and_resume_demand(demand_id, "Carlos Aprovador", "Revisado e aprovado, sem ressalvas.")

    with session_scope() as session:
        demand = SqlDemandRepository(session).get(demand_id)
    assert demand.status == "completed"

    assert {wi for _o, _p, wi, _u, _c in fake_client.attachments_linked} == {456}
    assert len(fake_client.attachments_uploaded) == 1
    # No PR identity was ever supplied — post_approval_evidence must return before attempting
    # either of these, exactly as it does for a webhook-sourced demand missing repository_id/
    # pull_request_id.
    assert fake_client.pr_comments == []
    assert fake_client.completed == []
