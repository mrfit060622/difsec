"""AI cost-orchestration Etapa E (ADR-0021): execute_batch_and_persist — the shared "submit a
batch, poll, persist one SpecialistExecution per item" mechanics application/audit_service.py
uses. Uses a fake BatchAIProvider (deterministic, no network/API cost, no real waiting beyond a
deliberately tiny timeout in the one test that exercises it)."""

from __future__ import annotations

import uuid

from psycortex.application.specialist_runner import BatchItem, execute_batch_and_persist
from psycortex.domain.entities import AuditRun, Project, SpecialistDefinition
from psycortex.domain.enums import SpecialistRole, StageStatus
from psycortex.domain.ports import BatchCompletionRequest, BatchJob, CompletionResult
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlAuditRepository, SqlPipelineRepository, SqlProjectRepository


class FakeBatchAIProvider:
    def __init__(self, results: dict[str, CompletionResult | None], status_sequence: list[str] | None = None):
        self._results = results
        self._status_sequence = list(status_sequence or ["ended"])
        self.submit_batch_calls: list[list[BatchCompletionRequest]] = []
        self.poll_batch_calls: list[str] = []

    def submit_batch(self, requests: list[BatchCompletionRequest]) -> BatchJob:
        self.submit_batch_calls.append(requests)
        status = self._status_sequence.pop(0) if len(self._status_sequence) > 1 else self._status_sequence[0]
        return BatchJob(batch_id="fake-batch-1", status=status)

    def poll_batch(self, batch_id: str) -> BatchJob:
        self.poll_batch_calls.append(batch_id)
        status = self._status_sequence.pop(0) if len(self._status_sequence) > 1 else self._status_sequence[0]
        return BatchJob(batch_id=batch_id, status=status)

    def fetch_batch_results(self, batch_id: str) -> dict[str, CompletionResult | None]:
        return self._results


def _make_project_and_audit_run(session) -> tuple[int, int]:
    project = SqlProjectRepository(session).create(Project(id=None, slug=f"test-{uuid.uuid4().hex[:8]}", name="Test Project"))
    run = SqlAuditRepository(session).create_run(AuditRun(id=None, project_id=project.id))
    return project.id, run.id


def _specialist(key: str, project_id: int) -> SpecialistDefinition:
    return SpecialistDefinition(id=None, project_id=project_id, key=key, role=key.title(), system_prompt_body="x")


def test_execute_batch_and_persist_empty_items_returns_empty_list_without_calling_provider():
    provider = FakeBatchAIProvider(results={})
    result = execute_batch_and_persist(provider, pipeline_repo=None, items=[], poll_interval_seconds=0.01, timeout_seconds=1.0)
    assert result == []
    assert provider.submit_batch_calls == []


def test_execute_batch_and_persist_persists_one_execution_per_item_with_via_batch_true():
    with session_scope() as session:
        project_id, audit_run_id = _make_project_and_audit_run(session)
        pipelines = SqlPipelineRepository(session)
        items = [
            BatchItem(specialist=_specialist("code-reviewer", project_id), role=SpecialistRole.ADVISOR, system_prompt="sys", user_message="msg A", audit_run_id=audit_run_id),
            BatchItem(specialist=_specialist("security-engineer", project_id), role=SpecialistRole.ADVISOR, system_prompt="sys", user_message="msg B", audit_run_id=audit_run_id),
        ]
        results = {
            "0": CompletionResult(text="finding A", model="claude-haiku-4-5", stop_reason="end_turn", usage={"input_tokens": 5, "output_tokens": 5}, raw_response={}, provider="anthropic"),
            "1": CompletionResult(text="finding B", model="claude-haiku-4-5", stop_reason="end_turn", usage={"input_tokens": 6, "output_tokens": 6}, raw_response={}, provider="anthropic"),
        }
        provider = FakeBatchAIProvider(results=results)

        executions = execute_batch_and_persist(provider, pipelines, items, poll_interval_seconds=0.01, timeout_seconds=5.0)

        assert executions is not None
        assert len(executions) == 2
        assert {e.specialist_key_snapshot for e in executions} == {"code-reviewer", "security-engineer"}
        assert all(e.via_batch is True for e in executions)
        assert all(e.status == StageStatus.COMPLETED for e in executions)
        assert all(e.provider_used == "anthropic" for e in executions)
        assert len(provider.submit_batch_calls[0]) == 2


def test_execute_batch_and_persist_honors_per_item_max_tokens():
    """Found the hard way (2026-08-22): a real audit response was truncated at the default 4096
    output tokens, producing invalid JSON that silently dropped real findings — BatchItem.max_tokens
    must actually reach the submitted CompletionRequest, not just exist as an unused field."""
    with session_scope() as session:
        project_id, audit_run_id = _make_project_and_audit_run(session)
        pipelines = SqlPipelineRepository(session)
        items = [BatchItem(specialist=_specialist("compliance-engineer", project_id), role=SpecialistRole.ADVISOR, system_prompt="sys", user_message="msg", audit_run_id=audit_run_id, max_tokens=16000)]
        results = {"0": CompletionResult(text="finding", model="claude-opus-5", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={}, provider="anthropic")}
        provider = FakeBatchAIProvider(results=results)

        execute_batch_and_persist(provider, pipelines, items, poll_interval_seconds=0.01, timeout_seconds=5.0)

        assert provider.submit_batch_calls[0][0].request.max_tokens == 16000


def test_execute_batch_and_persist_per_item_failure_persists_as_failed_not_the_whole_batch():
    with session_scope() as session:
        project_id, audit_run_id = _make_project_and_audit_run(session)
        pipelines = SqlPipelineRepository(session)
        items = [
            BatchItem(specialist=_specialist("code-reviewer", project_id), role=SpecialistRole.ADVISOR, system_prompt="sys", user_message="msg A", audit_run_id=audit_run_id),
            BatchItem(specialist=_specialist("security-engineer", project_id), role=SpecialistRole.ADVISOR, system_prompt="sys", user_message="msg B", audit_run_id=audit_run_id),
        ]
        results = {
            "0": CompletionResult(text="finding A", model="claude-haiku-4-5", stop_reason="end_turn", usage={"input_tokens": 5, "output_tokens": 5}, raw_response={}, provider="anthropic"),
            "1": None,  # errored/canceled/expired
        }
        provider = FakeBatchAIProvider(results=results)

        executions = execute_batch_and_persist(provider, pipelines, items, poll_interval_seconds=0.01, timeout_seconds=5.0)

        by_key = {e.specialist_key_snapshot: e for e in executions}
        assert by_key["code-reviewer"].status == StageStatus.COMPLETED
        assert by_key["security-engineer"].status == StageStatus.FAILED
        assert by_key["security-engineer"].error is not None


def test_execute_batch_and_persist_polls_until_ended():
    with session_scope() as session:
        project_id, audit_run_id = _make_project_and_audit_run(session)
        pipelines = SqlPipelineRepository(session)
        items = [BatchItem(specialist=_specialist("code-reviewer", project_id), role=SpecialistRole.ADVISOR, system_prompt="sys", user_message="msg", audit_run_id=audit_run_id)]
        results = {"0": CompletionResult(text="finding", model="claude-haiku-4-5", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={}, provider="anthropic")}
        provider = FakeBatchAIProvider(results=results, status_sequence=["in_progress", "in_progress", "ended"])

        executions = execute_batch_and_persist(provider, pipelines, items, poll_interval_seconds=0.01, timeout_seconds=5.0)

        assert executions is not None
        assert len(provider.poll_batch_calls) == 2  # two "in_progress" polls before "ended"


def test_execute_batch_and_persist_returns_none_and_persists_nothing_on_timeout():
    with session_scope() as session:
        project_id, audit_run_id = _make_project_and_audit_run(session)
        pipelines = SqlPipelineRepository(session)
        items = [BatchItem(specialist=_specialist("code-reviewer", project_id), role=SpecialistRole.ADVISOR, system_prompt="sys", user_message="msg", audit_run_id=audit_run_id)]
        # Never reaches "ended" — status_sequence always reports "in_progress".
        provider = FakeBatchAIProvider(results={}, status_sequence=["in_progress"])

        result = execute_batch_and_persist(provider, pipelines, items, poll_interval_seconds=0.01, timeout_seconds=0.05)

        assert result is None
        assert pipelines.list_executions_for_audit_run(audit_run_id) == []
