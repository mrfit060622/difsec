"""Parses Project.github_repo's Azure DevOps shape into (organization, project, repository) —
reads the exact same field git_repository_source.py already uses for git-protocol auth, so no
new Project field is needed to know which Azure DevOps org/project/repo a Project points at.

Kept separate from git_repository_source.py on purpose: that module builds a git-protocol auth
header for clone/fetch; this one is for REST calls (application/azure_devops_integration_service.py),
a genuinely different consumer of the same URL.
"""

from __future__ import annotations

from urllib.parse import urlparse


def parse_azure_devops_repo_url(url: str) -> tuple[str, str, str] | None:
    """"https://dev.azure.com/{org}/{project}/_git/{repo}" -> (org, project, repo). Returns None
    for anything else (a GitHub "owner/repo" shorthand, a malformed URL, a host this parser
    doesn't recognize) — never raises."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or (parsed.hostname or "").lower() != "dev.azure.com":
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) != 4 or parts[2] != "_git":
        return None
    organization, project, _git, repository = parts
    return organization, project, repository
