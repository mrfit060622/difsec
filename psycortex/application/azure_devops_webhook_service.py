"""Inbound counterpart to application/azure_devops_integration_service.py (outbound): turns an
Azure DevOps "git.pullrequest.created" Service Hooks webhook payload into a real git-diff
Demand, exactly as if a human had opened PsyCortex and submitted the same base/head refs by hand
(application/code_review_service.py:submit_git_diff_review does the actual work either way — this
module only parses the payload and keeps the PR identity).

Trigger: interface/api/routes_webhooks.py's POST route, which has already verified the shared
webhook secret before anything here runs.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from psycortex.application.code_review_service import submit_git_diff_review
from psycortex.container import get_repository_provider
from psycortex.domain.entities import Demand

logger = logging.getLogger(__name__)

_CREATED_EVENT_TYPE = "git.pullrequest.created"


@dataclass
class AzureDevOpsPullRequestEvent:
    event_type: str
    pull_request_id: int
    repository_id: str
    repository_name: str
    source_ref: str  # branch name, "refs/heads/" prefix already stripped
    target_ref: str
    work_item_ids: list[int] = field(default_factory=list)
    created_by_display_name: str | None = None


def _strip_ref_prefix(ref: str) -> str:
    return ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref


def parse_pull_request_event(payload: dict) -> AzureDevOpsPullRequestEvent | None:
    """Never raises: any missing/malformed required field degrades to None, which
    interface/api/routes_webhooks.py turns into a 400 (never a 500 — a malformed delivery from
    Azure DevOps is not this app's bug to crash on). `work_item_ids` defaults to an empty list —
    a PR with no linked work item is a perfectly normal payload, it just has nothing for
    application/azure_devops_integration_service.py to later attach evidence to."""
    event_type = payload.get("eventType")
    resource = payload.get("resource")
    if not isinstance(event_type, str) or not isinstance(resource, dict):
        return None

    pull_request_id = resource.get("pullRequestId")
    source_ref = resource.get("sourceRefName")
    target_ref = resource.get("targetRefName")
    repository = resource.get("repository")
    if not isinstance(pull_request_id, int) or not isinstance(source_ref, str) or not isinstance(target_ref, str):
        return None
    if not isinstance(repository, dict):
        return None
    repository_id = repository.get("id")
    repository_name = repository.get("name")
    if not isinstance(repository_id, str) or not isinstance(repository_name, str):
        return None

    work_item_ids: list[int] = []
    for ref in resource.get("workItemRefs") or []:
        if isinstance(ref, dict):
            raw_id = ref.get("id")
            try:
                work_item_ids.append(int(raw_id))
            except (TypeError, ValueError):
                continue

    created_by = resource.get("createdBy")
    created_by_display_name = created_by.get("displayName") if isinstance(created_by, dict) else None

    return AzureDevOpsPullRequestEvent(
        event_type=event_type,
        pull_request_id=pull_request_id,
        repository_id=repository_id,
        repository_name=repository_name,
        source_ref=_strip_ref_prefix(source_ref),
        target_ref=_strip_ref_prefix(target_ref),
        work_item_ids=work_item_ids,
        created_by_display_name=created_by_display_name if isinstance(created_by_display_name, str) else None,
    )


def _external_reference_key(repository_id: str, pull_request_id: int) -> str:
    return f"azure_devops:pr:{repository_id}:{pull_request_id}"


def handle_pull_request_created(project_slug: str, event: AzureDevOpsPullRequestEvent) -> tuple[Demand, bool]:
    """Returns (demand, created). Idempotent: Azure DevOps may redeliver the same
    "git.pullrequest.created" event (a timeout or non-2xx on our end, or its own retry policy) —
    looks up an existing Demand by its dedup key FIRST and returns it unchanged (created=False)
    rather than calling submit_git_diff_review a second time for the same PR. Raises ValueError
    for whatever submit_git_diff_review itself raises (unknown project, no repository resolved,
    ref not found) — interface/api/routes_webhooks.py turns that into a 400.
    """
    key = _external_reference_key(event.repository_id, event.pull_request_id)
    with get_repository_provider() as repos:
        existing = repos.demands.get_by_external_reference_key(key)
    if existing is not None:
        logger.info(
            "azure devops webhook: PR %s/%s already has demand=%s — redelivery ignored",
            event.repository_id, event.pull_request_id, existing.id,
        )
        return existing, False

    demand = submit_git_diff_review(project_slug, base_ref=event.target_ref, head_ref=event.source_ref)
    external_reference = {
        "system": "azure_devops",
        "repository_id": event.repository_id,
        "repository_name": event.repository_name,
        "pull_request_id": event.pull_request_id,
        "work_item_ids": event.work_item_ids,
        "source_ref": event.source_ref,
        "target_ref": event.target_ref,
    }
    with get_repository_provider() as repos:
        repos.demands.set_external_reference(demand.id, external_reference, key)
    demand.external_reference = external_reference
    demand.external_reference_key = key
    logger.info(
        "azure devops webhook: created demand=%s for PR %s/%s (%s -> %s)",
        demand.id, event.repository_id, event.pull_request_id, event.source_ref, event.target_ref,
    )
    return demand, True
