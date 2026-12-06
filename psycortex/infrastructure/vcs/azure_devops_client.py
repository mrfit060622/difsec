"""AzureDevOpsRestClient: the only implementation of domain.ports.AzureDevOpsClient. httpx +
PAT Basic auth (empty username, PAT as password — same convention
infrastructure/vcs/git_repository_source.py already uses for its git-protocol auth header,
just via httpx's own BasicAuth instead of a hand-built header). Retries via
infrastructure/retry.py:call_with_retry — the same shared policy
application/specialist_runner.py uses (Plano de Saneamento M9, 2026-10-10 — this and that module
used to each carry their own independent, drifting copy of the same fixed-retry-with-backoff
loop).

FLAG (see the approved plan): endpoint paths/payload shapes/api-version values below are from
Azure DevOps REST API v7.x public documentation, not verified against a live Azure DevOps
instance — confirm exact field names/api-version during rollout, ideally against a sandbox org
before pointing this at a real one.
"""

from __future__ import annotations

import logging
import re

import httpx

from psycortex.infrastructure.retry import call_with_retry

logger = logging.getLogger(__name__)

_API_VERSION = "7.1"
_WORK_ITEM_API_VERSION = "7.1-preview.3"
_LOOKUP_TIMEOUT_SECONDS = 10.0
_PULL_REQUEST_ARTIFACT_PATTERN = re.compile(r"^vstfs:///Git/PullRequestId/.+%2F(\d+)$", re.IGNORECASE)
# vstfs:///Git/PullRequestId/{project guid}%2F{repository guid}%2F{pull request id}
_PULL_REQUEST_ARTIFACT_REF_PATTERN = re.compile(r"^vstfs:///Git/PullRequestId/[^%]+%2F([^%]+)%2F(\d+)$", re.IGNORECASE)


class AzureDevOpsRestClient:
    def __init__(self, pat: str, timeout_seconds: float = 30.0):
        self._auth = httpx.BasicAuth(username="", password=pat)
        self._timeout = timeout_seconds

    def _request(self, method: str, url: str, **kwargs) -> httpx.Response:
        def _do_request() -> httpx.Response:
            response = httpx.request(method, url, auth=self._auth, timeout=self._timeout, **kwargs)
            response.raise_for_status()
            return response

        return call_with_retry(_do_request, description=f"Azure DevOps REST call {method} {url}")

    def test_connection(self, organization: str, project: str) -> None:
        """Plano de Saneamento M4 (2026-10-10): a cheap, read-only call (get this project — nothing
        to do with attachments/work items/PRs) a human can trigger from Settings to find out a
        PAT is invalid *before* an approval silently fails to post evidence, same incident class
        as demanda #25/#26 (2026-10-08/09: PAT invalid, 401 only ever discovered by reading server
        logs after the fact). Raises on any failure — same convention as every other method here;
        the caller (application/azure_devops_integration_service.py) is the one that turns that
        into a human-readable result."""
        # Projects is an organization-level resource: the project-scoped form
        # ({organization}/{project}/_apis/projects) 404s even with a valid PAT.
        url = f"https://dev.azure.com/{organization}/_apis/projects/{project}?api-version={_API_VERSION}"
        self._request("GET", url)

    def complete_pull_request(
        self, organization: str, project: str, repository_id: str, pull_request_id: int, last_merge_source_commit: str,
    ) -> None:
        url = (
            f"https://dev.azure.com/{organization}/{project}/_apis/git/repositories/{repository_id}"
            f"/pullrequests/{pull_request_id}?api-version={_API_VERSION}"
        )
        body = {
            "status": "completed",
            "lastMergeSourceCommit": {"commitId": last_merge_source_commit},
            "completionOptions": {"deleteSourceBranch": False, "bypassPolicy": False},
        }
        self._request("PATCH", url, json=body)

    def post_pull_request_comment(
        self, organization: str, project: str, repository_id: str, pull_request_id: int, markdown_text: str,
    ) -> None:
        url = (
            f"https://dev.azure.com/{organization}/{project}/_apis/git/repositories/{repository_id}"
            f"/pullrequests/{pull_request_id}/threads?api-version={_API_VERSION}"
        )
        body = {"comments": [{"parentCommentId": 0, "content": markdown_text, "commentType": "text"}], "status": "active"}
        self._request("POST", url, json=body)

    def _pull_request_url(self, organization: str, project: str, repository_id: str, pull_request_id: int) -> str:
        return (
            f"https://dev.azure.com/{organization}/{project}/_apis/git/repositories/{repository_id}"
            f"/pullrequests/{pull_request_id}"
        )

    def list_pull_request_threads(self, organization: str, project: str, repository_id: str, pull_request_id: int) -> list[dict]:
        """PLANO-DIFSEC E6: every comment thread of the PR, as {"id", "status", "comments": [{"id",
        "content"}]} — how DifSec finds the comments it posted before (by their hidden marker)."""
        url = f"{self._pull_request_url(organization, project, repository_id, pull_request_id)}/threads"
        payload = self._request("GET", url, params={"api-version": _API_VERSION}).json()
        return [
            {
                "id": t["id"],
                "status": t.get("status") or "",
                "comments": [{"id": c["id"], "content": c.get("content") or ""} for c in t.get("comments") or []],
            }
            for t in payload.get("value", [])
        ]

    def create_pull_request_thread(
        self, organization: str, project: str, repository_id: str, pull_request_id: int, markdown_text: str,
        file_path: str | None = None, line: int | None = None,
    ) -> int:
        """E6: a new thread, anchored at a line of the PR's version of `file_path` when given.
        Returns the thread id."""
        url = f"{self._pull_request_url(organization, project, repository_id, pull_request_id)}/threads"
        body: dict = {"comments": [{"parentCommentId": 0, "content": markdown_text, "commentType": "text"}], "status": "active"}
        if file_path:
            context: dict = {"filePath": "/" + file_path.lstrip("/")}
            if line:
                context["rightFileStart"] = {"line": line, "offset": 1}
                context["rightFileEnd"] = {"line": line, "offset": 1}
            body["threadContext"] = context
        response = self._request("POST", url, params={"api-version": _API_VERSION}, json=body)
        return response.json()["id"]

    def update_pull_request_comment(
        self, organization: str, project: str, repository_id: str, pull_request_id: int, thread_id: int, comment_id: int,
        markdown_text: str,
    ) -> None:
        url = f"{self._pull_request_url(organization, project, repository_id, pull_request_id)}/threads/{thread_id}/comments/{comment_id}"
        self._request("PATCH", url, params={"api-version": _API_VERSION}, json={"content": markdown_text})

    def set_pull_request_thread_status(
        self, organization: str, project: str, repository_id: str, pull_request_id: int, thread_id: int, status: str,
    ) -> None:
        url = f"{self._pull_request_url(organization, project, repository_id, pull_request_id)}/threads/{thread_id}"
        self._request("PATCH", url, params={"api-version": _API_VERSION}, json={"status": status})

    def create_pull_request_status(
        self, organization: str, project: str, repository_id: str, pull_request_id: int, state: str, description: str,
        genre: str, name: str, target_url: str | None = None,
    ) -> None:
        """E6: the PR status DifSec publishes (`state`: pending, succeeded, failed, error). A
        newer status for the same genre/name supersedes the older one on the PR page."""
        url = f"{self._pull_request_url(organization, project, repository_id, pull_request_id)}/statuses"
        body: dict = {"state": state, "description": description, "context": {"genre": genre, "name": name}}
        if target_url:
            body["targetUrl"] = target_url
        self._request("POST", url, params={"api-version": _API_VERSION}, json=body)

    def list_active_pull_requests(self, organization: str, project: str, repository_id: str) -> list[dict]:
        """E6 polling: every active PR of the repository, normalized (creator included: its
        `uniqueName` is the person's e-mail/UPN in this organization, its `id` a stable GUID)."""
        url = f"https://dev.azure.com/{organization}/{project}/_apis/git/repositories/{repository_id}/pullrequests"
        items: list[dict] = []
        skip = 0
        while True:
            payload = self._request("GET", url, params={
                "searchCriteria.status": "active", "$top": 100, "$skip": skip, "api-version": _API_VERSION,
            }).json()
            page = payload.get("value", [])
            items.extend(_normalize_pull_request(p) for p in page)
            if len(page) < 100:
                return items
            skip += 100

    def get_last_push_date(self, organization: str, project: str, repository_id: str, pull_request_id: int) -> str | None:
        """E6: when the PR's source last changed — the creation date of its newest iteration (each
        push is an iteration). The commit's own date can't tell: a rebase keeps old dates."""
        url = f"{self._pull_request_url(organization, project, repository_id, pull_request_id)}/iterations"
        payload = self._request("GET", url, params={"api-version": _API_VERSION}).json()
        iterations = payload.get("value", [])
        if not iterations:
            return None
        newest = max(iterations, key=lambda i: i.get("id") or 0)
        return newest.get("createdDate") or newest.get("updatedDate")

    def list_pull_request_work_item_ids(self, organization: str, project: str, repository_id: str, pull_request_id: int) -> list[int]:
        """E6 polling: the work items linked to the PR — where the approval's evidence goes."""
        url = f"{self._pull_request_url(organization, project, repository_id, pull_request_id)}/workitems"
        payload = self._request("GET", url, params={"api-version": _API_VERSION}).json()
        ids = []
        for item in payload.get("value", []):
            try:
                ids.append(int(item["id"]))
            except (KeyError, TypeError, ValueError):
                continue
        return ids

    def get_authenticated_user_id(self, organization: str) -> str:
        """E6: the id of the identity the PAT belongs to — the reviewer whose vote DifSec casts."""
        url = f"https://dev.azure.com/{organization}/_apis/connectionData"
        return self._request("GET", url).json()["authenticatedUser"]["id"]

    def vote_pull_request(
        self, organization: str, project: str, repository_id: str, pull_request_id: int, reviewer_id: str, vote: int,
    ) -> None:
        """E6: casts `vote` (10 approved) as `reviewer_id`. Idempotent: the same PUT again leaves
        the same vote. Never completes or merges the PR."""
        url = f"{self._pull_request_url(organization, project, repository_id, pull_request_id)}/reviewers/{reviewer_id}"
        self._request("PUT", url, params={"api-version": _API_VERSION}, json={"vote": vote})

    def upload_work_item_attachment(self, organization: str, project: str, file_name: str, content_bytes: bytes) -> str:
        url = (
            f"https://dev.azure.com/{organization}/{project}/_apis/wit/attachments"
            f"?fileName={file_name}&api-version={_WORK_ITEM_API_VERSION}"
        )
        response = self._request("POST", url, content=content_bytes, headers={"Content-Type": "application/octet-stream"})
        return response.json()["url"]

    def link_attachment_to_work_item(
        self, organization: str, project: str, work_item_id: int, attachment_url: str, comment: str,
    ) -> None:
        url = f"https://dev.azure.com/{organization}/{project}/_apis/wit/workitems/{work_item_id}?api-version={_WORK_ITEM_API_VERSION}"
        body = [{"op": "add", "path": "/relations/-", "value": {"rel": "AttachedFile", "url": attachment_url, "attributes": {"comment": comment}}}]
        self._request("PATCH", url, json=body, headers={"Content-Type": "application/json-patch+json"})

    def _lookup(self, url: str, params: dict[str, str] | None = None) -> dict | None:
        """Read-only GET for the interactive branch/PR search (application/code_review_service.py)
        — deliberately *not* through _request: that search fires on every keystroke, where a 404
        ("no PR with the number typed so far") is the common case, not a transient failure worth
        call_with_retry's 4s backoff. Returns None for a 404; raises for anything else."""
        response = httpx.get(url, params=params, auth=self._auth, timeout=_LOOKUP_TIMEOUT_SECONDS)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()

    def get_pull_request(self, organization: str, project: str, pull_request_id: int) -> dict | None:
        url = f"https://dev.azure.com/{organization}/{project}/_apis/git/pullrequests/{pull_request_id}"
        payload = self._lookup(url, {"api-version": _API_VERSION})
        return _normalize_pull_request(payload) if payload else None

    def list_pull_requests_by_source_branch(self, organization: str, project: str, repository: str, branch: str) -> list[dict]:
        """Every PR (active, completed or abandoned) ever opened from `branch`, newest first — one
        branch can carry several over a requirement's life."""
        url = f"https://dev.azure.com/{organization}/{project}/_apis/git/repositories/{repository}/pullrequests"
        payload = self._lookup(url, {
            "searchCriteria.sourceRefName": f"refs/heads/{branch}", "searchCriteria.status": "all", "api-version": _API_VERSION,
        })
        return [_normalize_pull_request(item) for item in (payload or {}).get("value", [])]

    def list_work_item_pull_request_ids(self, organization: str, project: str, work_item_id: int) -> list[int]:
        """Ids of the PRs linked to a work item (its "Pull Request" artifact links) — finds a
        requirement's PRs even when the branch name doesn't carry the requirement number."""
        url = f"https://dev.azure.com/{organization}/{project}/_apis/wit/workitems/{work_item_id}"
        payload = self._lookup(url, {"$expand": "relations", "api-version": _API_VERSION})
        ids: list[int] = []
        for relation in (payload or {}).get("relations") or []:
            # vstfs:///Git/PullRequestId/{project guid}%2F{repository guid}%2F{pull request id}
            match = _PULL_REQUEST_ARTIFACT_PATTERN.match(relation.get("url") or "")
            if match:
                ids.append(int(match.group(1)))
        return ids

    def list_bug_work_items(self, organization: str, project: str, top: int = 200) -> list[dict]:
        """Most recently changed Bug work items of the project, as {"id", "title"} — read-only
        (WIQL is a POST, but it never writes). Source of the golden set's "bugs que chegaram a
        produção" (PLANO-DIFSEC E1)."""
        wiql_url = f"https://dev.azure.com/{organization}/{project}/_apis/wit/wiql?$top={top}&api-version={_API_VERSION}"
        query = (
            "SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project "
            "AND [System.WorkItemType] = 'Bug' ORDER BY [System.ChangedDate] DESC"
        )
        ids = [item["id"] for item in self._request("POST", wiql_url, json={"query": query}).json().get("workItems", [])][:top]
        items: list[dict] = []
        for start in range(0, len(ids), 200):  # the batch GET takes at most 200 ids
            batch = ",".join(str(i) for i in ids[start:start + 200])
            url = f"https://dev.azure.com/{organization}/{project}/_apis/wit/workitems"
            payload = self._lookup(url, {"ids": batch, "fields": "System.Id,System.Title", "api-version": _API_VERSION})
            for item in (payload or {}).get("value", []):
                items.append({"id": item["id"], "title": (item.get("fields") or {}).get("System.Title") or ""})
        return items

    def get_work_items(self, organization: str, project: str, work_item_ids: list[int]) -> list[dict]:
        """{"id", "type", "title"} for each id that exists — read-only, batched 200 at a time."""
        items: list[dict] = []
        for start in range(0, len(work_item_ids), 200):
            batch = ",".join(str(i) for i in work_item_ids[start:start + 200])
            url = f"https://dev.azure.com/{organization}/{project}/_apis/wit/workitems"
            payload = self._lookup(url, {
                "ids": batch, "fields": "System.Id,System.WorkItemType,System.Title", "errorPolicy": "omit", "api-version": _API_VERSION,
            })
            for item in (payload or {}).get("value", []):
                if not item:
                    continue  # errorPolicy=omit returns null for ids that don't exist
                fields = item.get("fields") or {}
                items.append({"id": item["id"], "type": fields.get("System.WorkItemType") or "", "title": fields.get("System.Title") or ""})
        return items

    def list_work_item_pull_request_refs(self, organization: str, project: str, work_item_id: int) -> list[tuple[str, int]]:
        """Like list_work_item_pull_request_ids, but keeps which repository (GUID) each linked PR
        belongs to — a work item can link PRs of several repositories, including ones that no
        longer exist."""
        url = f"https://dev.azure.com/{organization}/{project}/_apis/wit/workitems/{work_item_id}"
        payload = self._lookup(url, {"$expand": "relations", "api-version": _API_VERSION})
        refs: list[tuple[str, int]] = []
        for relation in (payload or {}).get("relations") or []:
            match = _PULL_REQUEST_ARTIFACT_REF_PATTERN.match(relation.get("url") or "")
            if match:
                refs.append((match.group(1).lower(), int(match.group(2))))
        return refs

    def get_repository(self, organization: str, project: str, repository: str) -> dict | None:
        url = f"https://dev.azure.com/{organization}/{project}/_apis/git/repositories/{repository}"
        payload = self._lookup(url, {"api-version": _API_VERSION})
        return {"id": payload["id"].lower(), "name": payload["name"]} if payload else None

    def get_repository_pull_request(self, organization: str, project: str, repository: str, pull_request_id: int) -> dict | None:
        url = f"https://dev.azure.com/{organization}/{project}/_apis/git/repositories/{repository}/pullrequests/{pull_request_id}"
        payload = self._lookup(url, {"api-version": _API_VERSION})
        return _normalize_pull_request(payload) if payload else None


def _normalize_pull_request(payload: dict) -> dict:
    return {
        "id": payload["pullRequestId"],
        "title": payload.get("title") or "",
        "status": payload.get("status") or "",
        "repository": (payload.get("repository") or {}).get("name") or "",
        "source_branch": (payload.get("sourceRefName") or "").removeprefix("refs/heads/"),
        "target_branch": (payload.get("targetRefName") or "").removeprefix("refs/heads/"),
        "source_commit": (payload.get("lastMergeSourceCommit") or {}).get("commitId"),
        "target_commit": (payload.get("lastMergeTargetCommit") or {}).get("commitId"),
        "created_by": (payload.get("createdBy") or {}).get("displayName") or "",
        # E6: the creator's identity — uniqueName is the e-mail/UPN, id a stable GUID.
        "created_by_unique_name": (payload.get("createdBy") or {}).get("uniqueName") or "",
        "created_by_id": (payload.get("createdBy") or {}).get("id") or "",
        "repository_id": ((payload.get("repository") or {}).get("id") or "").lower(),
        "created_at": payload.get("creationDate"),
        # E6: who reviewed and how they voted (10 approved, 5 approved with suggestions, 0 no vote,
        # -5 waiting for author, -10 rejected).
        "reviewers": [
            {"name": r.get("displayName") or "", "unique_name": r.get("uniqueName") or "", "vote": int(r.get("vote") or 0)}
            for r in payload.get("reviewers") or []
        ],
    }
