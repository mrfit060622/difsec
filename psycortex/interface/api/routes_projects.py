from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from psycortex.application import azure_devops_integration_service
from psycortex.container import get_repository_provider, get_repository_source
from psycortex.infrastructure.deploy.profile_redaction import merge_deployment_profile, project_for_api
from psycortex.interface.api.schemas import UpdateProjectSettingsRequest

router = APIRouter(prefix="/projects", tags=["projects"])


@router.get("")
def list_projects() -> JSONResponse:
    """Frontend project-switcher: every tenant this deployment knows about. Not project-scoped
    itself (there is no project yet to scope it to) — same shape every other list route in this
    file returns, just without a slug prefix."""
    with get_repository_provider() as repos:
        projects = repos.projects.list_all()
    return JSONResponse(content=jsonable_encoder([project_for_api(p) for p in projects]))


@router.get("/{slug}/specialists")
def list_specialists(slug: str) -> JSONResponse:
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
        if project is None:
            raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
        specialists = repos.projects.list_specialists(project.id)
    return JSONResponse(content=jsonable_encoder(specialists))


@router.patch("/{slug}/settings")
def update_project_settings(slug: str, payload: UpdateProjectSettingsRequest) -> JSONResponse:
    """The only three Project fields with a dynamic write path today — same one
    scripts/seed_project.py already uses when it reads project.yaml, just reachable without
    editing a file and re-seeding. `model_fields_set` is what makes this a real PATCH: a field
    the caller never mentioned is left exactly as it was, not overwritten with the schema's
    default (None)."""
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
        if project is None:
            raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")

        fields_sent = payload.model_fields_set
        if "mentor_review_mode_enabled" in fields_sent and payload.mentor_review_mode_enabled is not None:
            repos.projects.update_mentor_review_mode(project.id, payload.mentor_review_mode_enabled)
        if "repository_path" in fields_sent:
            repos.projects.update_repository_path(project.id, payload.repository_path)
        if "github_repo" in fields_sent:
            repos.projects.update_github_repo(project.id, payload.github_repo)
        if "git_diff_trigger_mode" in fields_sent and payload.git_diff_trigger_mode is not None:
            repos.projects.update_git_diff_trigger_mode(project.id, payload.git_diff_trigger_mode)
        if "deployment_profile" in fields_sent and payload.deployment_profile is not None:
            # A deep merge, never a raw replace: GET already returns deployment_profile with its
            # database.connection_string redacted (profile_redaction.py) — a frontend form that
            # round-trips "what GET returned" back through this PATCH must never be able to
            # clobber the real stored secret with that redacted display value just because the
            # user left the field blank / didn't touch it.
            merged = merge_deployment_profile(project.deployment_profile, payload.deployment_profile)
            repos.projects.update_deployment_profile(project.id, merged)
        if "specialist_concurrency" in fields_sent and payload.specialist_concurrency is not None:
            repos.projects.update_specialist_concurrency(project.id, payload.specialist_concurrency)

        updated = repos.projects.get_by_id(project.id)
    return JSONResponse(content=jsonable_encoder(project_for_api(updated)))


@router.post("/{slug}/test-repository-connection")
def test_repository_connection(slug: str) -> JSONResponse:
    """Actually attempts to resolve the project's currently-saved repository (local path clone/
    fetch, or nothing configured) and reports why it failed — unlike RepositorySource.
    fetch_local_path (used by the pipeline itself), which must degrade to a bare None so a
    demand run is never blocked by a repository problem. This is the diagnostic counterpart the
    Settings page calls on demand; it can take a while (a real clone/fetch attempt, same
    timeouts as the pipeline's own), which is why it's a POST a human clicks, not something
    polled automatically."""
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
        if project is None:
            raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")

    path, error = get_repository_source().check_connection(project)
    return JSONResponse(content={"connected": path is not None, "path": str(path) if path else None, "error": error})


@router.post("/{slug}/test-azure-devops-connection")
def test_azure_devops_connection(slug: str) -> JSONResponse:
    """Plano de Saneamento M4 (2026-10-10) — distinct from test-repository-connection above: that
    one tests git-protocol access to the repository (clone/fetch, works fine via a local
    `repository_path` checkout with the OS's own git credentials); this one tests the
    `AZURE_DEVOPS_PAT`-authenticated REST calls `application/azure_devops_integration_service.py`
    makes to post approval evidence, PR comments, and PR completion — a separate credential path
    that can be broken (as it was for demandas #25/#26, 2026-10-08/09) while repository access
    works perfectly fine."""
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
        if project is None:
            raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")

    connected, error = azure_devops_integration_service.test_connection(project)
    return JSONResponse(content={"connected": connected, "error": error})
