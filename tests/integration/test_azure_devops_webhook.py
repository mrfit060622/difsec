"""POST /api/webhooks/azure-devops/{project_slug}/{secret}/pull-request end to end: real local
git repo (branch vs branch, same fixture as test_code_review_api.py) standing in for the Azure
DevOps-hosted one -> demand created from the PR's source/target refs -> full pipeline -> always
needs_human_review, never auto-completes, even for a verdict with zero recommendations (the
behavioral fork specific to webhook-sourced demands — see
pipeline_orchestrator.py:run_demand_pipeline).
"""

from __future__ import annotations

import subprocess

import pytest
from fastapi.testclient import TestClient

from psycortex.application.azure_devops_webhook_service import parse_pull_request_event
from psycortex.application.demand_service import approve_and_resume_demand, reject_demand
from psycortex.config import get_settings
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlDemandRepository, SqlProjectRepository
from psycortex.main import app
from tests.integration.test_code_review_api import _prepare_repo_and_project

pytestmark = pytest.mark.skipif(subprocess.run(["git", "--version"], capture_output=True).returncode != 0, reason="git not available")

SLUG = "default"
SECRET = "test-webhook-secret"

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


def _pr_payload(pull_request_id: int = 42) -> dict:
    return {
        "eventType": "git.pullrequest.created",
        "resource": {
            "pullRequestId": pull_request_id,
            "sourceRefName": "refs/heads/feature-x",
            "targetRefName": "refs/heads/main",
            "repository": {"id": "repo-guid-123", "name": "LegacyApp"},
            "workItemRefs": [{"id": "456", "url": "https://x"}, {"id": "789", "url": "https://x"}],
            "createdBy": {"displayName": "Ana Dev"},
        },
    }


def test_parse_pull_request_event_extracts_fields_and_strips_ref_prefix():
    event = parse_pull_request_event(_pr_payload())
    assert event is not None
    assert event.event_type == "git.pullrequest.created"
    assert event.pull_request_id == 42
    assert event.repository_id == "repo-guid-123"
    assert event.source_ref == "feature-x"  # "refs/heads/" prefix stripped
    assert event.target_ref == "main"
    assert event.work_item_ids == [456, 789]
    assert event.created_by_display_name == "Ana Dev"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.pop("eventType"),
        lambda p: p["resource"].pop("pullRequestId"),
        lambda p: p["resource"].pop("sourceRefName"),
        lambda p: p["resource"].pop("repository"),
        lambda p: p["resource"]["repository"].pop("id"),
    ],
)
def test_parse_pull_request_event_returns_none_for_malformed_payload(mutate):
    payload = _pr_payload()
    mutate(payload)
    assert parse_pull_request_event(payload) is None


def test_webhook_route_404_without_correct_secret(monkeypatch):
    monkeypatch.setattr(get_settings(), "azure_devops_webhook_secret", SECRET)
    client = TestClient(app)
    response = client.post(f"/api/webhooks/azure-devops/{SLUG}/wrong-secret/pull-request", json=_pr_payload())
    assert response.status_code == 404


def test_webhook_route_404_when_secret_not_configured(monkeypatch):
    monkeypatch.setattr(get_settings(), "azure_devops_webhook_secret", "")
    client = TestClient(app)
    response = client.post(f"/api/webhooks/azure-devops/{SLUG}/{SECRET}/pull-request", json=_pr_payload())
    assert response.status_code == 404


def test_webhook_route_malformed_json_returns_400(monkeypatch):
    monkeypatch.setattr(get_settings(), "azure_devops_webhook_secret", SECRET)
    client = TestClient(app)
    response = client.post(
        f"/api/webhooks/azure-devops/{SLUG}/{SECRET}/pull-request",
        content=b"not json", headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 400


def test_webhook_route_ignores_non_created_event_types(monkeypatch):
    monkeypatch.setattr(get_settings(), "azure_devops_webhook_secret", SECRET)
    client = TestClient(app)
    payload = _pr_payload()
    payload["eventType"] = "git.pullrequest.updated"
    response = client.post(f"/api/webhooks/azure-devops/{SLUG}/{SECRET}/pull-request", json=payload)
    assert response.status_code == 200
    # PLANO-DIFSEC E6 finds PRs by polling (application/pr_polling_service.py) and depends on no
    # webhook at all: "updated" stays ignored.
    assert response.json() == {"status": "ignored", "eventType": "git.pullrequest.updated"}


def test_webhook_creates_demand_that_always_needs_human_review_even_for_a_clean_verdict(tmp_path, monkeypatch):
    """The behavioral fork: an ordinary demand with this exact verdict (aprovado, zero
    recommendations) auto-completes (see test_pipeline_orchestrator.py's own equivalent) — a
    webhook-sourced one must not, regardless of how clean the Committee's verdict is."""
    _prepare_repo_and_project(tmp_path, SLUG)
    monkeypatch.setattr(get_settings(), "azure_devops_webhook_secret", SECRET)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())

    client = TestClient(app)
    response = client.post(f"/api/webhooks/azure-devops/{SLUG}/{SECRET}/pull-request", json=_pr_payload())

    assert response.status_code == 200
    body = response.json()
    assert body["created"] is True
    demand_id = body["demand_id"]

    with session_scope() as session:
        demand = SqlDemandRepository(session).get(demand_id)
    assert demand.status == "needs_human_review"  # never "completed", despite the clean verdict
    assert demand.external_reference == {
        "system": "azure_devops",
        "repository_id": "repo-guid-123",
        "repository_name": "LegacyApp",
        "pull_request_id": 42,
        "work_item_ids": [456, 789],
        "source_ref": "feature-x",
        "target_ref": "main",
    }
    assert demand.external_reference_key == "azure_devops:pr:repo-guid-123:42"


def test_webhook_redelivery_does_not_duplicate_the_demand(tmp_path, monkeypatch):
    _prepare_repo_and_project(tmp_path, SLUG)
    monkeypatch.setattr(get_settings(), "azure_devops_webhook_secret", SECRET)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())

    client = TestClient(app)
    payload = _pr_payload(pull_request_id=99)
    first = client.post(f"/api/webhooks/azure-devops/{SLUG}/{SECRET}/pull-request", json=payload)
    second = client.post(f"/api/webhooks/azure-devops/{SLUG}/{SECRET}/pull-request", json=payload)

    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["created"] is True
    assert second.json()["created"] is False
    assert first.json()["demand_id"] == second.json()["demand_id"]


class FakeAzureDevOpsClient:
    def __init__(self, test_connection_error: Exception | None = None, upload_error: Exception | None = None):
        self.completed: list[tuple] = []
        self.votes: list[tuple] = []
        self.pr_comments: list[tuple] = []
        self.attachments_uploaded: list[tuple] = []
        self.attachments_linked: list[tuple] = []
        self.test_connection_calls: list[tuple] = []
        self._test_connection_error = test_connection_error
        self._upload_error = upload_error

    def test_connection(self, organization, project):
        self.test_connection_calls.append((organization, project))
        if self._test_connection_error is not None:
            raise self._test_connection_error

    def complete_pull_request(self, organization, project, repository_id, pull_request_id, last_merge_source_commit):
        self.completed.append((organization, project, repository_id, pull_request_id, last_merge_source_commit))

    def post_pull_request_comment(self, organization, project, repository_id, pull_request_id, markdown_text):
        self.pr_comments.append((organization, project, repository_id, pull_request_id, markdown_text))

    def upload_work_item_attachment(self, organization, project, file_name, content_bytes):
        if self._upload_error is not None:
            raise self._upload_error
        self.attachments_uploaded.append((organization, project, file_name, content_bytes))
        return f"https://fake/attachments/{file_name}"

    def link_attachment_to_work_item(self, organization, project, work_item_id, attachment_url, comment):
        self.attachments_linked.append((organization, project, work_item_id, attachment_url, comment))

    # PLANO-DIFSEC E6: the integration reads the PR back before acting (state, source commit) and
    # looks for its own comment before posting it.
    def get_repository_pull_request(self, organization, project, repository, pull_request_id):
        return {"id": pull_request_id, "status": "active", "source_commit": None, "reviewers": []}

    # PLANO-DIFSEC E6: a human approval is the PAT identity's vote 10 — never a completion/merge.
    def get_authenticated_user_id(self, organization):
        return "pat-user-id"

    def vote_pull_request(self, organization, project, repository_id, pull_request_id, reviewer_id, vote):
        self.votes.append((organization, project, repository_id, pull_request_id, reviewer_id, vote))

    def list_pull_request_threads(self, organization, project, repository_id, pull_request_id):
        return [
            {"id": i, "status": "active", "comments": [{"id": 1, "content": text}]}
            for i, (_o, _p, _r, pr, text) in enumerate(self.pr_comments, start=1) if pr == pull_request_id
        ]


def _allow_decision_execution(monkeypatch) -> None:
    """PLANO-DIFSEC E6: carrying out a human decision on Azure DevOps needs
    ConfiguracaoReview.ExecutarDecisaoNoAzure on — off by default."""
    monkeypatch.setattr("psycortex.application.azure_devops_integration_service.decision_execution_enabled", lambda: True)


def _create_pr_demand_via_webhook(tmp_path, monkeypatch, pull_request_id: int) -> int:
    # Deliberately does NOT touch github_repo: "default" is a real, shared, actively-used
    # project in this environment, and submit_git_diff_review (via RepositorySource.
    # check_connection) prefers github_repo over repository_path when both are set — if a
    # repo_cache/default clone already exists on disk, a fetch there reuses that clone's
    # already-configured git remote, ignoring whatever github_repo says, since `git fetch
    # origin` doesn't repoint an existing remote. Keeping github_repo untouched here (same as
    # every other passing test above) means this still resolves via repository_path, exactly
    # like them.
    _prepare_repo_and_project(tmp_path, SLUG)
    monkeypatch.setattr(get_settings(), "azure_devops_webhook_secret", SECRET)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())

    client = TestClient(app)
    response = client.post(f"/api/webhooks/azure-devops/{SLUG}/{SECRET}/pull-request", json=_pr_payload(pull_request_id))
    assert response.status_code == 200
    return response.json()["demand_id"]


def _with_temporary_github_repo(url: str):
    """Context manager: sets "default"'s github_repo to `url` for the duration of the block,
    then restores whatever was there before — "default" is a real project this environment
    actively uses outside these tests, so its github_repo must never be left pointed at a fake
    test URL once a test finishes. Only application/azure_devops_integration_service.py's org/
    project-name parsing ever reads github_repo at approve/reject time — submit_git_diff_review
    already ran (see _create_pr_demand_via_webhook above) before this is ever set, so it never
    sees or acts on this temporary value."""
    from contextlib import contextmanager

    @contextmanager
    def _cm():
        with session_scope() as session:
            projects = SqlProjectRepository(session)
            project = projects.get_by_slug(SLUG)
            original = project.github_repo
            projects.update_github_repo(project.id, url)
        try:
            yield
        finally:
            with session_scope() as session:
                projects = SqlProjectRepository(session)
                projects.update_github_repo(projects.get_by_slug(SLUG).id, original)

    return _cm()


def test_approving_a_pr_demand_posts_evidence_attaches_to_work_items_and_votes_approved(tmp_path, monkeypatch):
    demand_id = _create_pr_demand_via_webhook(tmp_path, monkeypatch, pull_request_id=111)
    _allow_decision_execution(monkeypatch)
    fake_client = FakeAzureDevOpsClient()
    monkeypatch.setattr("psycortex.application.azure_devops_integration_service.get_azure_devops_client", lambda: fake_client)

    with _with_temporary_github_repo("https://dev.azure.com/acme-org/AcmeProject/_git/LegacyApp"):
        approve_and_resume_demand(demand_id, "Carlos Aprovador", "Revisado e aprovado, sem ressalvas.")

    with session_scope() as session:
        demand = SqlDemandRepository(session).get(demand_id)
    assert demand.status == "completed"

    # One attachment uploaded+linked per linked work item (456 and 789 from _pr_payload).
    assert {wi for _o, _p, wi, _u, _c in fake_client.attachments_linked} == {456, 789}
    assert len(fake_client.attachments_uploaded) == 2
    assert fake_client.attachments_uploaded[0][0] == "acme-org"  # organization parsed from github_repo
    assert fake_client.attachments_uploaded[0][1] == "AcmeProject"

    assert len(fake_client.pr_comments) == 1
    assert "aprovada" in fake_client.pr_comments[0][4].lower()

    # PLANO-DIFSEC E6 (tech lead, 2026-10-24): the approval is the PAT identity's vote 10; DifSec
    # never completes or merges the PR.
    assert fake_client.votes == [("acme-org", "AcmeProject", "repo-guid-123", 111, "pat-user-id", 10)]
    assert fake_client.completed == []

    # Plano de Saneamento M5 (2026-10-10): a fully successful post clears/keeps clear the field a
    # human checks in the UI to know whether evidence actually reached the work item.
    assert demand.evidence_post_error is None


def test_a_failed_evidence_post_is_recorded_on_the_demand_not_only_logged(tmp_path, monkeypatch):
    """Real incident (demandas #25/#26, 2026-10-08/09): an invalid PAT made every attachment
    attempt fail with 401, and the only record of it was a server log line — the demand itself
    showed "completed" with no way to tell evidence never reached the work item. Plano de
    Saneamento M5: the failure must now be readable from the demand itself, not just the log."""
    demand_id = _create_pr_demand_via_webhook(tmp_path, monkeypatch, pull_request_id=333)
    _allow_decision_execution(monkeypatch)
    fake_client = FakeAzureDevOpsClient(upload_error=RuntimeError("401 Unauthorized"))
    monkeypatch.setattr("psycortex.application.azure_devops_integration_service.get_azure_devops_client", lambda: fake_client)

    with _with_temporary_github_repo("https://dev.azure.com/acme-org/AcmeProject/_git/LegacyApp"):
        approve_and_resume_demand(demand_id, "Carlos Aprovador", "Revisado e aprovado, sem ressalvas.")

    with session_scope() as session:
        demand = SqlDemandRepository(session).get(demand_id)
    # The demand's own outcome is still unaffected by the Azure DevOps-side failure (this
    # module's long-standing non-fatal contract) — only evidence_post_error changes.
    assert demand.status == "completed"
    assert demand.evidence_post_error is not None
    assert "401 Unauthorized" in demand.evidence_post_error
    assert "456" in demand.evidence_post_error and "789" in demand.evidence_post_error
    # Nothing was actually attached — the failure is real, not partial.
    assert fake_client.attachments_uploaded == []


def test_rejecting_a_pr_demand_posts_a_comment_but_never_completes_the_pr(tmp_path, monkeypatch):
    demand_id = _create_pr_demand_via_webhook(tmp_path, monkeypatch, pull_request_id=222)
    _allow_decision_execution(monkeypatch)
    fake_client = FakeAzureDevOpsClient()
    monkeypatch.setattr("psycortex.application.azure_devops_integration_service.get_azure_devops_client", lambda: fake_client)

    with _with_temporary_github_repo("https://dev.azure.com/acme-org/AcmeProject/_git/LegacyApp"):
        reject_demand(demand_id, "Carlos Aprovador", "Não atende ao padrão de nomenclatura.")

    with session_scope() as session:
        demand = SqlDemandRepository(session).get(demand_id)
    assert demand.status == "rejected"

    assert fake_client.completed == []
    assert fake_client.attachments_uploaded == []
    assert len(fake_client.pr_comments) == 1
    assert "reprovada" in fake_client.pr_comments[0][4].lower()
    assert "padrão de nomenclatura" in fake_client.pr_comments[0][4]


def test_test_connection_reports_success_without_touching_any_pr_or_work_item(monkeypatch):
    """Plano de Saneamento M4 (2026-10-10): a human-triggered diagnostic — must stay read-only
    (no attachment/comment/completion call) regardless of outcome."""
    from psycortex.application import azure_devops_integration_service

    fake_client = FakeAzureDevOpsClient()
    monkeypatch.setattr("psycortex.application.azure_devops_integration_service.get_azure_devops_client", lambda: fake_client)

    with _with_temporary_github_repo("https://dev.azure.com/acme-org/AcmeProject/_git/LegacyApp"):
        with session_scope() as session:
            project = SqlProjectRepository(session).get_by_slug(SLUG)
            connected, error = azure_devops_integration_service.test_connection(project)

    assert connected is True
    assert error is None
    assert fake_client.test_connection_calls == [("acme-org", "AcmeProject")]
    assert fake_client.completed == []
    assert fake_client.attachments_uploaded == []
    assert fake_client.pr_comments == []


def test_test_connection_reports_the_real_failure_reason_never_raises(monkeypatch):
    """Real incident (demandas #25/#26, 2026-10-08/09): an invalid PAT returned 401 and nobody
    knew until the server log was read after the fact — this is the check meant to catch that
    before an approval, so it must degrade to (False, reason), never raise into the caller."""
    from psycortex.application import azure_devops_integration_service

    fake_client = FakeAzureDevOpsClient(test_connection_error=RuntimeError("401 Unauthorized"))
    monkeypatch.setattr("psycortex.application.azure_devops_integration_service.get_azure_devops_client", lambda: fake_client)

    with _with_temporary_github_repo("https://dev.azure.com/acme-org/AcmeProject/_git/LegacyApp"):
        with session_scope() as session:
            project = SqlProjectRepository(session).get_by_slug(SLUG)
            connected, error = azure_devops_integration_service.test_connection(project)

    assert connected is False
    assert error == "401 Unauthorized"


def test_test_connection_route_200s_with_the_diagnostic_result(tmp_path, monkeypatch):
    fake_client = FakeAzureDevOpsClient()
    monkeypatch.setattr("psycortex.application.azure_devops_integration_service.get_azure_devops_client", lambda: fake_client)

    with _with_temporary_github_repo("https://dev.azure.com/acme-org/AcmeProject/_git/LegacyApp"):
        response = TestClient(app).post(f"/api/projects/{SLUG}/test-azure-devops-connection")

    assert response.status_code == 200
    assert response.json() == {"connected": True, "error": None}


def test_test_connection_route_404s_for_unknown_project():
    response = TestClient(app).post("/api/projects/does-not-exist/test-azure-devops-connection")
    assert response.status_code == 404


def test_with_decision_execution_off_an_approval_stays_in_psycortex_and_says_so(tmp_path, monkeypatch):
    """PLANO-DIFSEC E6: the human decision holds in PsyCortex; nothing reaches the PR or the work
    items until ExecutarDecisaoNoAzure is on, and the demand says why."""
    from psycortex.application import azure_devops_integration_service

    demand_id = _create_pr_demand_via_webhook(tmp_path, monkeypatch, pull_request_id=444)
    fake_client = FakeAzureDevOpsClient()
    monkeypatch.setattr("psycortex.application.azure_devops_integration_service.get_azure_devops_client", lambda: fake_client)

    with _with_temporary_github_repo("https://dev.azure.com/acme-org/AcmeProject/_git/LegacyApp"):
        approve_and_resume_demand(demand_id, "Carlos Aprovador", "Revisado e aprovado, sem ressalvas.")

    with session_scope() as session:
        demand = SqlDemandRepository(session).get(demand_id)
    assert demand.status == "completed"
    assert demand.evidence_post_error == azure_devops_integration_service.DESLIGADO
    assert fake_client.completed == [] and fake_client.pr_comments == [] and fake_client.attachments_uploaded == []


def test_approving_twice_votes_once(tmp_path, monkeypatch):
    """PLANO-DIFSEC E6: approve -> reopen -> approve again repeats nothing on Azure DevOps."""
    from psycortex.application.demand_service import reopen_demand

    demand_id = _create_pr_demand_via_webhook(tmp_path, monkeypatch, pull_request_id=555)
    _allow_decision_execution(monkeypatch)
    fake_client = FakeAzureDevOpsClient()
    monkeypatch.setattr("psycortex.application.azure_devops_integration_service.get_azure_devops_client", lambda: fake_client)

    with _with_temporary_github_repo("https://dev.azure.com/acme-org/AcmeProject/_git/LegacyApp"):
        approve_and_resume_demand(demand_id, "Carlos Aprovador", "Revisado e aprovado.")
        reopen_demand(demand_id)
        approve_and_resume_demand(demand_id, "Carlos Aprovador", "Revisado e aprovado de novo.")

    assert len(fake_client.votes) == 1 and fake_client.completed == []
    assert len(fake_client.pr_comments) == 1
    assert len(fake_client.attachments_uploaded) == 2
