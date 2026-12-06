"""Demand.consult_repository (per-demand override, independent of whether the project even has
a repository_path configured): when False, run_pipeline_for_demand must never resolve a local
repository path for that demand — the Context Engine step degrades exactly the same way an unset
Project.repository_path already does, with zero changes needed in pipeline_orchestrator.py
itself (PipelineDependencies.repository_path is the only switch it checks).
"""

from __future__ import annotations

import uuid
from pathlib import Path

from psycortex.application.demand_service import create_demand, ensure_project, run_pipeline_for_demand
from psycortex.domain.entities import SpecialistDefinition
from psycortex.domain.enums import StageType
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlPipelineRepository, SqlProjectRepository
from tests.fakes import FakeGraphMemory

_DISTINCTIVE_DEPENDENCY = "acme-widget-sdk-v9"

APPROVE_JSON = """```json
{"status": "aprovado", "findings": "OK", "risks": "", "recommendations": "", "justification": "Meets checklist."}
```"""
IMPLEMENTER_JSON = """```json
{"analysis": "Implemented.", "components_researched": [], "decision_candidate": null}
```"""


class RecordingAIProvider:
    def __init__(self):
        self.prompts_by_specialist: dict[str, str] = {}

    def complete(self, request: CompletionRequest) -> CompletionResult:
        key = request.metadata.get("specialist_key", "")
        self.prompts_by_specialist[key] = request.system_prompt
        text = IMPLEMENTER_JSON if "Software Engineer" in request.system_prompt else APPROVE_JSON
        return CompletionResult(text=text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def _seed_project_with_repo(slug: str, repo_path: Path) -> None:
    project = ensure_project(slug)
    with session_scope() as session:
        projects = SqlProjectRepository(session)
        projects.update_repository_path(project.id, str(repo_path))
        projects.upsert_specialist(
            SpecialistDefinition(
                id=None, project_id=project.id, key="software-engineer", role="Software Engineer",
                system_prompt_body="Implements the smallest change.", trigger_keywords=["implement", "add", "endpoint"],
            )
        )


def _make_fake_repo(root: Path) -> Path:
    repo = root / "fake_repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text(f"{_DISTINCTIVE_DEPENDENCY}==1.0\n", encoding="utf-8")
    return repo


def test_consult_repository_false_skips_context_even_with_a_repository_configured(tmp_path: Path, monkeypatch):
    fake_repo = _make_fake_repo(tmp_path)
    slug = f"consult-repo-off-{uuid.uuid4().hex[:8]}"
    _seed_project_with_repo(slug, fake_repo)

    provider = RecordingAIProvider()
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: provider)
    monkeypatch.setattr("psycortex.application.demand_service.get_graph_memory", lambda: FakeGraphMemory())

    demand = create_demand(slug, "Add input validation", "Add input validation to the endpoint.", consult_repository=False)
    run_pipeline_for_demand(demand.id)

    with session_scope() as session:
        pipelines = SqlPipelineRepository(session)
        run = pipelines.get_run_by_demand(demand.id)
        exec_stage = next(s for s in pipelines.list_stages(run.id) if s.stage_type == StageType.SPECIALIST_EXECUTION)
        assert exec_stage.output_json["project_context"]["repository_path"] is None

    assert _DISTINCTIVE_DEPENDENCY not in provider.prompts_by_specialist["software-engineer"]
    assert "Project context" not in provider.prompts_by_specialist["software-engineer"]


def test_consult_repository_true_still_reads_the_configured_repository(tmp_path: Path, monkeypatch):
    """Contrast case: the default (True) must keep today's behavior unchanged."""
    fake_repo = _make_fake_repo(tmp_path)
    slug = f"consult-repo-on-{uuid.uuid4().hex[:8]}"
    _seed_project_with_repo(slug, fake_repo)

    provider = RecordingAIProvider()
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: provider)
    monkeypatch.setattr("psycortex.application.demand_service.get_graph_memory", lambda: FakeGraphMemory())

    demand = create_demand(slug, "Add input validation", "Add input validation to the endpoint.")
    run_pipeline_for_demand(demand.id)

    assert _DISTINCTIVE_DEPENDENCY in provider.prompts_by_specialist["software-engineer"]
