"""Módulo git-diff review: the first concrete "code review" workflow — read a real branch-vs-
branch diff from the project's configured repository and run it through the normal Demand
pipeline as a `git_diff_review`-typed demand, so the Committee's consolidated verdict (risks,
approved/rejected/pending items, recommendations) becomes the code-review report. Reuses every
existing pipeline stage; the only new things are how the demand's text is built and the
dedicated `git_diff_review` change type (see projects/default/committee_convocation.yaml and
committee_service.convene_roster's `ignore_self_review`) that guarantees Igris/Tank/Bellion
(code-reviewer/security-engineer/chief-architect) sit on the Committee for every diff review,
regardless of what the diff's own content happens to match via routing.

Trigger is manual only through this module's own entry point (submit_git_diff_review) — the
inbound Azure DevOps PR webhook (application/azure_devops_webhook_service.py) is a second,
automatic entry point that also lands here, calling this exact function with the refs it
extracts from the webhook payload.
"""

from __future__ import annotations

import difflib
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from psycortex.application.code_access_log_service import log_code_access
from psycortex.application.demand_service import create_demand
from psycortex.application.diff_analysis_service import ignored_file_patterns
from psycortex.config import get_settings
from psycortex.container import get_azure_devops_client, get_repository_provider, get_repository_source
from psycortex.domain.entities import Demand, DemandFileArtifact
from psycortex.domain.enums import CodeAccessSource
from psycortex.domain.ports import AzureDevOpsClient
from psycortex.infrastructure.context.secret_scanner import redact_secret_content
from psycortex.infrastructure.vcs.azure_devops_url import parse_azure_devops_repo_url
from psycortex.infrastructure.vcs.git_diff_reader import read_branch_diff, search_branches as _search_branches

logger = logging.getLogger(__name__)

_TITLE_PREFIX = "Revisão de código"

# Mirrors git_diff_reader._MAX_DIFF_CHARS — same "degrade, don't block" rationale (a diff bigger
# than this still gets reviewed, just truncated and clearly marked), duplicated as a local
# constant rather than importing a private name across modules.
_MAX_PASTED_DIFF_CHARS = 60_000

# Real incident (2026-10-06): diff_text above was already truncated at _MAX_DIFF_CHARS, but the
# *file list* had no cap at all — two real demands compared a feature branch against the wrong
# base_ref (`main`, when the branch had actually diverged from `develop`/a hotfix line), each
# producing 6800+ "changed" files (down to Visual Studio's own `.wsuo` cache file) and a ~817,000
# character description. Most of that was the file list alone, not the diff — and it's exactly
# why 9 of 11 specialists then failed outright with 500s from the Claude Bridge (prompt far too
# large). Capped the same "degrade, don't block" way diff_text already is.
_MAX_CHANGED_FILES_LISTED = 200

# Fixed trigger phrase this module always writes into the generated demand text — matched by
# projects/default/committee_convocation.yaml's `manual_diff_review` change_type, same mechanism
# as git_diff_review's own fixed opening sentence below. Specific enough to never accidentally
# match a free-text demand.
_PASTED_DIFF_TRIGGER_PHRASE = "revisão de código via diff colado manualmente"

# Real incident (demanda #25, 2026-10-07): a manual git-diff review submitted with the optional
# "work item" field left blank never gets its committee opinion attached anywhere — there's no
# work item to attach it to, so the human has to remember to copy the number in by hand every
# time. This project's real branch naming convention already encodes that number in the branch
# itself — "feature/dev2/R35896", "Feature/dev1/APP_V009.6.0/R38368-on-develop", or a bare
# "Hotfix/dev8/LogCadastralOrdenacaoData-on-APP_V009.5.2.12/38055" — always its own path
# segment, optionally "R"-prefixed, optionally followed by the "-on-<base>" suffix
# NewCodeReviewPage.tsx already parses for the base branch. A segment that isn't *purely* that
# (e.g. "APP_V009.5.1.8.19", a version string, not a ticket) deliberately does not match — this
# is only ever a convenience default for the common case, never a guess dressed up as certainty.
_WORK_ITEM_IN_BRANCH_NAME_PATTERN = re.compile(r"^r?(\d{4,7})$", re.IGNORECASE)

# A search typed as a bare number — optionally marked as a pull request ("PR 10604", "!10604") or
# a requirement ("R38064", "#38064") — see search_review_candidates.
_ID_QUERY_PATTERN = re.compile(r"^(pr|r|#|!)?\s*(\d{1,7})$", re.IGNORECASE)
_MAX_LINKED_PULL_REQUESTS = 10
_PULL_REQUEST_LOOKUP_WORKERS = 8

# The search screen queries on every keystroke, each one re-listing the PRs of mostly the same
# branches — a short-lived cache keeps that from multiplying into hundreds of Azure DevOps calls.
_BRANCH_PULL_REQUESTS_CACHE_SECONDS = 60.0
_branch_pull_requests_cache: dict[tuple[str, str, str, str], tuple[float, list[dict]]] = {}


def extract_work_item_id_from_branch_name(head_ref: str) -> int | None:
    for segment in reversed(head_ref.split("/")):
        candidate = re.sub(r"-on-[a-zA-Z0-9/_.-]+$", "", segment)
        match = _WORK_ITEM_IN_BRANCH_NAME_PATTERN.match(candidate)
        if match:
            return int(match.group(1))
    return None


def _build_demand_text(
    base_ref: str, head_ref: str, diff_text: str, changed_files: list[str],
    omitted_sensitive_files: list[str], redacted_secret_patterns: list[str], truncated: bool,
    ignored_files: list[str] | None = None,
) -> tuple[str, str]:
    title = f"{_TITLE_PREFIX}: {head_ref} → {base_ref}"

    if changed_files:
        file_lines = [f"- {f}" for f in changed_files[:_MAX_CHANGED_FILES_LISTED]]
        if len(changed_files) > _MAX_CHANGED_FILES_LISTED:
            file_lines.append(
                f"- ... (+{len(changed_files) - _MAX_CHANGED_FILES_LISTED} arquivo(s) adicional(is) "
                "omitido(s) da lista — se este número for muito maior que o esperado para esta mudança, "
                "verifique se `base_ref` é mesmo o ponto certo de comparação)"
            )
    else:
        file_lines = ["(nenhum arquivo alterado detectado)"]
    lines = [
        f"Revisão de código via git diff: comparação de `{head_ref}` contra `{base_ref}` "
        f"(diff de três pontos, o mesmo que uma pull request mostraria).",
        "",
        f"Arquivos alterados ({len(changed_files)}):",
        *file_lines,
    ]
    if omitted_sensitive_files:
        lines += [
            "",
            f"Arquivos omitidos do diff por conterem padrão de nome sensível (nunca lidos para este "
            f"review): {', '.join(omitted_sensitive_files)}.",
        ]
    if ignored_files:
        lines += [
            "",
            f"Arquivos fora do diff abaixo por estarem em ArquivosIgnorados (gerados ou binários, não "
            f"revisados): {', '.join(ignored_files)}.",
        ]
    if redacted_secret_patterns:
        lines += [
            "",
            f"Segredo(s) detectado(s) no conteúdo do diff e redigido(s) antes desta revisão (padrão: "
            f"{', '.join(redacted_secret_patterns)}). O valor real nunca foi lido pelo Comitê.",
        ]
    if truncated:
        lines.append("\nAviso: o diff abaixo foi truncado por tamanho. Analise o que está disponível.")
    lines += ["", "Diff:", "```diff", diff_text, "```"]

    return title, "\n".join(lines)


def _resolve_repository_path(project_slug: str) -> str:
    """Shared by submit_git_diff_review and search_branches below.

    Deliberately NOT the same precedence RepositorySource._resolve uses for the rest of the
    pipeline (application/demand_service.py:_build_pipeline_deps, where github_repo — cloned/
    synced into repo_cache_dir — takes precedence over repository_path). That precedence is
    right for building Context Engine summaries (a shallow, app-managed `--depth 1` clone of just
    the default branch is fine, even preferred, for "what does this codebase generally look
    like"), but wrong here: a real incident (2026-10-05) found this made the git-diff-review/
    branch-search flows silently search the shallow github_repo clone — which, being `--depth 1`
    of one branch, has NONE of a real repository's hundreds of feature branches — even though
    the project also had a literal, complete local checkout configured in repository_path with
    full history. Reading a specific branch's diff or finding a specific ticket's branch
    genuinely needs that full history, so here repository_path (a human already maintains it as
    a real, complete clone) wins when set; github_repo-driven cloning is only the fallback for a
    project with no local checkout at all (the webhook-only deployment shape). Raises ValueError
    for every precondition failure, same convention as the rest of this module.
    """
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
        if project is None:
            raise ValueError(f"Projeto desconhecido: '{project_slug}'. Rode scripts/seed_project.py primeiro.")

    if project.repository_path and Path(project.repository_path).is_dir():
        repository_path = project.repository_path
    else:
        local_path, resolve_error = get_repository_source().check_connection(project)
        if local_path is None:
            raise ValueError(
                resolve_error or
                f"Projeto '{project_slug}' não tem repositório configurado. Defina o caminho local ou a URL remota em "
                "Configurações antes de rodar uma revisão de git diff."
            )
        repository_path = str(local_path)

    get_repository_source().refresh_remote_refs(Path(repository_path))
    return repository_path


def search_branches(project_slug: str, query: str) -> list[str]:
    """The "find my ticket's branch" search behind the git-diff review screen — see
    infrastructure/vcs/git_diff_reader.py:search_branches for the matching logic. Raises
    ValueError for the same repository-resolution failures submit_git_diff_review raises; a
    query with no matches (as opposed to no repository at all) is not an error, just an empty
    list."""
    repository_path = _resolve_repository_path(project_slug)
    return _search_branches(Path(repository_path), query)


def _list_branch_pull_requests(client: AzureDevOpsClient, organization: str, azure_project: str, repository: str, branch: str) -> list[dict]:
    key = (organization, azure_project, repository, branch)
    cached = _branch_pull_requests_cache.get(key)
    if cached is not None and time.monotonic() - cached[0] < _BRANCH_PULL_REQUESTS_CACHE_SECONDS:
        return cached[1]
    pull_requests = client.list_pull_requests_by_source_branch(organization, azure_project, repository, branch)
    _branch_pull_requests_cache[key] = (time.monotonic(), pull_requests)
    return pull_requests


def _find_pull_requests(
    azure_repo: tuple[str, str, str], id_prefix: str | None, number: int | None, branches: list[str],
) -> list[dict]:
    """Every PR of this project's repository the search should show, each tagged with how it was
    found (`matched_by`): the PR whose id is the number typed, the PRs linked to the work item
    with that number, and the PRs opened from each branch whose name matched."""
    organization, azure_project, repository = azure_repo
    client = get_azure_devops_client()
    found: dict[int, dict] = {}

    def add(pull_request: dict | None, matched_by: str) -> None:
        # A PR id / work item number is project-wide — only this project's own repository counts.
        if pull_request and pull_request["repository"].lower() == repository.lower() and pull_request["id"] not in found:
            found[pull_request["id"]] = {**pull_request, "matched_by": matched_by}

    with ThreadPoolExecutor(max_workers=_PULL_REQUEST_LOOKUP_WORKERS) as pool:
        if number is not None and id_prefix != "r":
            add(client.get_pull_request(organization, azure_project, number), "pull_request_id")
        if number is not None and id_prefix not in ("pr", "!"):
            linked_ids = client.list_work_item_pull_request_ids(organization, azure_project, number)[:_MAX_LINKED_PULL_REQUESTS]
            for pull_request in pool.map(lambda pr_id: client.get_pull_request(organization, azure_project, pr_id), linked_ids):
                add(pull_request, "work_item")
        per_branch = pool.map(lambda branch: _list_branch_pull_requests(client, organization, azure_project, repository, branch), branches)
        for pull_requests in per_branch:
            for pull_request in pull_requests:
                add(pull_request, "branch")

    return sorted(found.values(), key=lambda pr: (pr["matched_by"] != "pull_request_id", -pr["id"]))


def _pull_request_candidate(pull_request: dict, queried_number: int | None) -> dict:
    branch = pull_request["source_branch"]
    if pull_request["status"] == "active" or not (pull_request["source_commit"] and pull_request["target_commit"]):
        head_ref, base_ref = branch, pull_request["target_branch"]
    else:
        # A completed/abandoned PR is reviewed at the exact commits it was closed with: the
        # branch may be gone or have moved on to the requirement's next PR, and once merged a
        # diff against the target branch's current tip is empty.
        head_ref, base_ref = pull_request["source_commit"], pull_request["target_commit"]
    work_item_id = queried_number if pull_request["matched_by"] == "work_item" else extract_work_item_id_from_branch_name(branch)
    return {
        "branch": branch, "head_ref": head_ref, "base_ref": base_ref, "work_item_id": work_item_id,
        "pull_request_id": pull_request["id"], "pull_request_title": pull_request["title"],
        "pull_request_status": pull_request["status"], "target_branch": pull_request["target_branch"],
        "created_by": pull_request["created_by"], "created_at": pull_request["created_at"],
        "matched_by": pull_request["matched_by"],
    }


def search_review_candidates(project_slug: str, query: str) -> list[dict]:
    """search_branches above plus the pull requests behind each result, and the reverse lookup: a
    number typed is also tried as a pull request id and as a work item id (its linked PRs). One
    row per pull request — a single requirement often has several, from the same branch or from
    different ones, and the id is what tells them apart — followed by one row per matching branch
    that has none. "PR 10604"/"!10604" searches only by PR id, "R38064" only by requirement.

    Pull request data needs the project's github_repo to be an Azure DevOps URL and a working
    AZURE_DEVOPS_PAT; without them (or if Azure DevOps fails) this degrades to the same
    branch-only result search_branches gives, never an error.
    """
    repository_path = Path(_resolve_repository_path(project_slug))
    id_match = _ID_QUERY_PATTERN.match(query.strip())
    id_prefix = (id_match.group(1) or "").lower() if id_match else None
    number = int(id_match.group(2)) if id_match else None

    if id_prefix in ("pr", "!"):
        branches: list[str] = []
    else:
        branches = _search_branches(repository_path, id_match.group(2) if id_prefix == "#" else query)

    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
    azure_repo = parse_azure_devops_repo_url((project.github_repo if project else None) or "")
    pull_requests: list[dict] = []
    if azure_repo is not None and get_settings().azure_devops_pat:
        try:
            pull_requests = _find_pull_requests(azure_repo, id_prefix, number, branches)
        except Exception as exc:  # noqa: BLE001 — see docstring: the branch-only result still stands
            logger.warning("project=%s: busca de pull requests no Azure DevOps falhou (q=%r): %s", project_slug, query, exc)

    candidates = [_pull_request_candidate(pull_request, number) for pull_request in pull_requests]
    branches_with_pull_request = {candidate["branch"] for candidate in candidates}
    for branch in branches:
        if branch not in branches_with_pull_request:
            candidates.append({
                "branch": branch, "head_ref": branch, "base_ref": None,
                "work_item_id": extract_work_item_id_from_branch_name(branch),
                "pull_request_id": None, "pull_request_title": None, "pull_request_status": None,
                "target_branch": None, "created_by": None, "created_at": None, "matched_by": "branch",
            })
    return candidates


def submit_git_diff_review(
    project_slug: str, base_ref: str, head_ref: str, origin: Demand | None = None, origin_context: str = "",
) -> Demand:
    """Raises ValueError for every precondition failure (unknown project, no repository_path
    configured, unreadable ref/diff) — same convention as demand_service.create_demand and
    audit_service.start_audit_run, so the API route's existing `except ValueError` -> 400/404
    handling covers this without a new error-translation path.

    `origin_context` (a correction's prior committee findings, from
    application/correction_service.py:build_origin_context) is stored on `Demand.origin_context`,
    deliberately never folded into `description` — description drives keyword-based routing, and
    a whole prior committee opinion's worth of cross-domain vocabulary in it inflates the
    implementer roster far beyond what the new diff alone warrants. See
    domain/entities.py:Demand.origin_context.
    """
    repository_path = _resolve_repository_path(project_slug)

    # read_branch_diff itself now refuses (via diff.error) a comparison touching an absurd
    # number of files *before* ever computing the full-content diff — see its own
    # _MAX_CHANGED_FILES_ALLOWED docstring. No separate check needed here.
    # PLANO-DIFSEC E3: ConfiguracaoReview.ArquivosIgnorados never reach a reviewer.
    diff = read_branch_diff(Path(repository_path), base_ref, head_ref, ignored_patterns=ignored_file_patterns())
    if diff.error:
        raise ValueError(diff.error)

    title, description = _build_demand_text(
        base_ref, head_ref, diff.diff_text, diff.changed_files,
        diff.omitted_sensitive_files, diff.redacted_secret_patterns, diff.truncated, diff.ignored_files,
    )
    if origin is not None:
        title = f"Correção #{origin.id} — {title}"
    demand = create_demand(
        project_slug, title, description,
        origin_demand_id=origin.id if origin else None, analyzed_commit=diff.head_sha,
        origin_context=origin_context or None, base_commit=diff.merge_base_sha,
    )
    log_code_access(
        demand.project_id, CodeAccessSource.GIT_DIFF_REVIEW, repository_path, len(diff.changed_files),
        demand_id=demand.id, detail=", ".join(diff.changed_files[:20]) or None,
    )
    # Records *which* files changed now (cheap, already known from the diff above) — the full
    # content of each is deliberately NOT fetched here: application/demand_artifact_service.py
    # fetches it via `git show` only once this demand is actually approved, per the "sempre baixa
    # do arquivo inteiro depois de aprovado" requirement (a demand that ends up rejected never
    # pays for that repo I/O or stores content that will never be deployed).
    if diff.changed_files:
        with get_repository_provider() as repos:
            for file_path in diff.changed_files:
                repos.demand_file_artifacts.create(
                    DemandFileArtifact(id=None, demand_id=demand.id, file_path=file_path, source="git_diff")
                )
    return demand


def _slugify_title(title: str) -> str:
    """A demand's own title turned into a safe filename — the fallback when a human submitting a
    pasted diff doesn't want to type a file path. `.sql` is the deliberate default extension: the
    dominant real use case for a nameless pasted diff so far has been a SQL Server procedure/
    script fix, and it's what application/deployment_service.py's migration-scripts step actually
    globs for (`*.sql`) — a fallback file with any other extension would never be picked up by a
    real deploy anyway. A human who's pasting something else (application code, a config file...)
    should still type the real path; this is a convenience default, not a guess at file type."""
    slug = re.sub(r"[^\w\s-]", "", title, flags=re.UNICODE).strip().lower()
    slug = re.sub(r"[\s_-]+", "-", slug).strip("-")
    return f"{slug[:80] or 'arquivo'}.sql"


def _build_pasted_diff_demand_text(user_title: str, user_description: str, diff_text: str, redacted_secret_patterns: list[str], truncated: bool) -> tuple[str, str]:
    lines = [
        user_description.strip(),
        "",
        f"{_PASTED_DIFF_TRIGGER_PHRASE.capitalize()}: nenhum repositório foi consultado para esta "
        "demanda; a análise se baseia só no diff abaixo, gerado a partir do código antes/depois "
        "colado pelo analista.",
    ]
    if redacted_secret_patterns:
        lines += [
            "",
            f"Segredo(s) detectado(s) no conteúdo colado e redigido(s) antes desta revisão (padrão: "
            f"{', '.join(redacted_secret_patterns)}). O valor real nunca foi lido pelo Comitê.",
        ]
    if truncated:
        lines.append("\nAviso: o diff abaixo foi truncado por tamanho. Analise o que está disponível.")
    lines += ["", "Diff:", "```diff", diff_text, "```"]

    return user_title, "\n".join(lines)


def submit_pasted_diff_review(
    project_slug: str, title: str, description: str, before_code: str, after_code: str, file_path: str | None = None,
    submitted_by: str | None = None, submitted_by_level: str | None = None, origin_demand_id: int | None = None,
    origin_context: str | None = None,
) -> Demand:
    """The "sem repositório configurado" counterpart to submit_git_diff_review above: no git
    checkout involved at all — before_code/after_code are turned into a unified diff via the
    stdlib difflib (no new dependency), redacted for content-level secrets the same way a real
    git diff already is, and embedded into the demand text with a distinct fixed trigger phrase
    so the Committee still gets the guaranteed code-reviewer/security-engineer/chief-architect
    roster (manual_diff_review change_type), same as a real git-diff review — this is still
    fundamentally a code review, just sourced from pasted text instead of two git refs.

    `file_path` (optional, never a diff hunk): the human already has the complete "depois" text
    right here at submission — unlike the git flow, there's no later `git show` to fetch it with,
    so it's captured now or never. `application/demand_artifact_service.py` writes it to disk
    once this demand is approved, so it's ready to deploy exactly like a git-diff demand's files
    are. Left blank, it's derived from the demand's own title (see _slugify_title) — a human who
    doesn't want to bother naming the file still gets one, just a less precise one than if they'd
    typed it themselves.

    `origin_context` is stored on `Demand.origin_context`, kept out of `description` for the same
    routing reason documented on submit_git_diff_review above.
    """
    diff_lines = difflib.unified_diff(
        before_code.splitlines(keepends=True), after_code.splitlines(keepends=True), fromfile="antes", tofile="depois",
    )
    diff_text = "".join(diff_lines)
    diff_text, redacted_patterns = redact_secret_content(diff_text)

    truncated = len(diff_text) > _MAX_PASTED_DIFF_CHARS
    if truncated:
        diff_text = diff_text[:_MAX_PASTED_DIFF_CHARS] + "\n\n... [diff truncado: excedeu o limite de tamanho] ..."

    final_title, final_description = _build_pasted_diff_demand_text(title, description, diff_text, redacted_patterns, truncated)
    demand = create_demand(
        project_slug, final_title, final_description, submitted_by=submitted_by,
        consult_repository=False, submitted_by_level=submitted_by_level, origin_demand_id=origin_demand_id,
        origin_context=origin_context,
    )
    # Unlike the git flow, the full content is redacted+stored right away — after_code is already
    # the complete "depois" text, redacted the same way the embedded diff above is, and there's
    # no later fetch step for a pasted demand to defer it to.
    redacted_after_code, _redacted_patterns = redact_secret_content(after_code)
    resolved_file_path = file_path.strip() if file_path and file_path.strip() else _slugify_title(title)
    with get_repository_provider() as repos:
        repos.demand_file_artifacts.create(
            DemandFileArtifact(id=None, demand_id=demand.id, file_path=resolved_file_path, source="pasted_diff", content=redacted_after_code)
        )
    return demand
