"""Módulo 07 acceptance check: when a Project's repository_path is set, the Context Engine's
output actually reaches the specialist's prompt end to end — not just unit-tested in isolation.
When repository_path is unset (the default), behavior is unchanged from before this module."""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path

import pytest

from psycortex.application.demand_service import ensure_project
from psycortex.application.pipeline_orchestrator import PipelineDependencies, run_demand_pipeline
from psycortex.config import get_settings
from psycortex.domain.config import ProjectRuntimeConfig
from psycortex.domain.entities import Demand, SpecialistDefinition
from psycortex.domain.enums import StageType
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.context.filesystem_context_engine import FilesystemContextEngine
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import (
    SqlDemandRepository,
    SqlDocumentRepository,
    SqlKnowledgeRepository,
    SqlMentorRepository,
    SqlPlaybookSnapshotRepository,
    SqlPipelineRepository,
    SqlProjectRepository,
)
from psycortex.infrastructure.docgen.engine import DocgenEngine
from tests.fakes import FakeGraphMemory

pytestmark = pytest.mark.skipif(subprocess.run(["git", "--version"], capture_output=True).returncode != 0, reason="git not available")

APPROVE_JSON = """```json
{"status": "aprovado", "findings": "OK", "risks": "", "recommendations": "", "justification": "Meets checklist."}
```"""
IMPLEMENTER_JSON = """```json
{"analysis": "Implemented.", "components_researched": [], "decision_candidate": null}
```"""

_DISTINCTIVE_DEPENDENCY = "acme-widget-sdk-v9"


class RecordingAIProvider:
    def __init__(self):
        self.prompts_by_specialist: dict[str, str] = {}

    def complete(self, request: CompletionRequest) -> CompletionResult:
        key = request.metadata.get("specialist_key", "")
        self.prompts_by_specialist[key] = request.system_prompt
        text = IMPLEMENTER_JSON if "Software Engineer" in request.system_prompt else APPROVE_JSON
        return CompletionResult(text=text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def _make_fake_repo(root: Path) -> Path:
    repo = root / "fake_repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text(f"{_DISTINCTIVE_DEPENDENCY}==1.0\n", encoding="utf-8")
    return repo


def _seed(session, slug: str) -> tuple[int, list[SpecialistDefinition]]:
    projects = SqlProjectRepository(session)
    project = ensure_project(slug)
    specialists = [
        projects.upsert_specialist(
            SpecialistDefinition(
                id=None, project_id=project.id, key="software-engineer", role="Software Engineer",
                system_prompt_body="Implements the smallest change.", trigger_keywords=["implement", "add", "endpoint"],
            )
        ),
        projects.upsert_specialist(
            SpecialistDefinition(
                id=None, project_id=project.id, key="code-reviewer", role="Code Reviewer",
                system_prompt_body="Reviews PRs critically.", is_committee_eligible=True,
            )
        ),
    ]
    return project.id, specialists


def _config() -> ProjectRuntimeConfig:
    return ProjectRuntimeConfig(
        change_type_config={"code_change": {"keywords": ["implement", "add", "endpoint"], "specialists": ["code-reviewer"]}},
        fallback_specialist_key="software-engineer",
        committee_round_cap=2,
    )


def _make_deps(session, provider, project_id: int, repository_path: str | None, tmp_path: Path) -> PipelineDependencies:
    settings = get_settings()
    return PipelineDependencies(
        ai_provider=provider,
        pipeline_repo=SqlPipelineRepository(session),
        document_repo=SqlDocumentRepository(session),
        knowledge_repo=SqlKnowledgeRepository(session),
        mentor_repo=SqlMentorRepository(session),
        playbook_snapshot_repo=SqlPlaybookSnapshotRepository(session),
        docgen_engine=DocgenEngine(projects_root=settings.projects_root),
        context_engine=FilesystemContextEngine(),
        graph_memory=FakeGraphMemory(),
        commit=session.commit,
        projects_root=settings.projects_root,
        project_slug="default",
        project_id=project_id,
        docs_output_dir=tmp_path,
        repository_path=repository_path,
    )


def test_repository_context_reaches_specialist_prompt(tmp_path: Path):
    fake_repo = _make_fake_repo(tmp_path)
    slug = f"context-wiring-{uuid.uuid4().hex[:8]}"

    with session_scope() as session:
        project_id, specialists = _seed(session, slug)
        demand = SqlDemandRepository(session).create(
            Demand(id=None, project_id=project_id, title="Add input validation", description="Add input validation to the endpoint.")
        )
        provider = RecordingAIProvider()
        deps = _make_deps(session, provider, project_id, str(fake_repo), tmp_path)

        run = run_demand_pipeline(deps, demand, specialists, _config())

        exec_stage = next(s for s in deps.pipeline_repo.list_stages(run.id) if s.stage_type == StageType.SPECIALIST_EXECUTION)
        assert exec_stage.output_json["project_context"]["repository_path"] == str(fake_repo)
        assert "Python (pip)" in exec_stage.output_json["project_context"]["detected_languages"]

    assert _DISTINCTIVE_DEPENDENCY in provider.prompts_by_specialist["software-engineer"]
    assert "Repository/context information for this demand" in provider.prompts_by_specialist["software-engineer"]


def test_git_diff_review_demand_skips_the_general_repository_scan(tmp_path: Path):
    """User-reported problem (2026-10-07): a git-diff-review demand's prompt was *also* getting a
    full Context Engine scan (top-level directories, detected languages, README excerpt) bolted
    on top of the diff that's already the demand's complete, resolved subject matter — perceived
    as "comparing the whole codebase" instead of reviewing just the change. A demand whose
    description already carries the fixed git-diff-review trigger phrase must skip
    FilesystemContextEngine.build_context entirely (the real repo here only has the distinctive
    dependency file — if the scan ran, it would leak into the prompt exactly like the other test
    above proves it does for an ordinary demand)."""
    fake_repo = _make_fake_repo(tmp_path)
    slug = f"context-wiring-diff-{uuid.uuid4().hex[:8]}"

    with session_scope() as session:
        project_id, specialists = _seed(session, slug)
        demand = SqlDemandRepository(session).create(
            Demand(
                id=None, project_id=project_id, title="Revisão de código: feature-x → main",
                description="Revisão de código via git diff: comparação de `feature-x` contra `main`.\n\nDiff:\n```diff\n+line\n```",
            )
        )
        provider = RecordingAIProvider()
        deps = _make_deps(session, provider, project_id, str(fake_repo), tmp_path)

        run = run_demand_pipeline(deps, demand, specialists, _config())

        exec_stage = next(s for s in deps.pipeline_repo.list_stages(run.id) if s.stage_type == StageType.SPECIALIST_EXECUTION)
        assert exec_stage.output_json["project_context"]["skipped_general_scan_diff_already_embedded"] is True

    assert _DISTINCTIVE_DEPENDENCY not in provider.prompts_by_specialist["software-engineer"]
    assert "diff completo já está no texto da demanda" in provider.prompts_by_specialist["software-engineer"]


def test_no_repository_path_means_no_project_context_section(tmp_path: Path):
    slug = f"context-wiring-none-{uuid.uuid4().hex[:8]}"

    with session_scope() as session:
        project_id, specialists = _seed(session, slug)
        demand = SqlDemandRepository(session).create(
            Demand(id=None, project_id=project_id, title="Add input validation", description="Add input validation to the endpoint.")
        )
        provider = RecordingAIProvider()
        deps = _make_deps(session, provider, project_id, None, tmp_path)

        run_demand_pipeline(deps, demand, specialists, _config())

    assert "Project context" not in provider.prompts_by_specialist["software-engineer"]
