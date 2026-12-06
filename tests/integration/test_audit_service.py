"""Módulo 09 (Auditor, ADR-0011): audit_service.run_audit orchestrates a proactive,
repository-wide scan by a fixed specialist roster — verifies the roadmap's own done-criterion
(a known vulnerability produces a high-severity finding, with zero file modification), the
explicit-failure contract for an unconfigured repository, and graceful handling of a specialist
that doesn't return parseable JSON.
"""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path

import pytest

from psycortex.application.audit_service import compute_audit_cost_summary, get_audit_run_detail, run_audit, start_audit_run
from psycortex.application.demand_service import ensure_project
from psycortex.config import Settings
from psycortex.domain.entities import SpecialistDefinition
from psycortex.domain.enums import AuditCategory, AuditSeverity, StageStatus
from psycortex.domain.ports import BatchCompletionRequest, BatchJob, CompletionRequest, CompletionResult
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlAuditRepository, SqlPipelineRepository, SqlProjectRepository
from psycortex.infrastructure.vcs.git_repository_source import GitBackedRepositorySource

FINDING_RESPONSE = """```json
{"findings": [
  {"severity": "critical", "category": "security", "location": "app/settings.py",
   "description": "Hardcoded API key found in source.", "recommendation": "Move to a secret manager.",
   "confidence": 0.95}
]}
```"""


class CountingAIProvider:
    def __init__(self, response_text: str):
        self._response_text = response_text
        self.calls = 0

    def complete(self, request: CompletionRequest) -> CompletionResult:
        self.calls += 1
        return CompletionResult(text=self._response_text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


class CountingBatchAIProvider:
    """AI cost-orchestration Etapa E (ADR-0021): a CountingAIProvider that also implements
    BatchAIProvider, so `isinstance(provider, BatchAIProvider)` is True and run_audit takes the
    batch path. `complete_calls` tracks the synchronous fallback separately from `submit_batch`,
    so a test can assert exactly which path a given roster actually went through.
    """

    def __init__(self, response_text: str, status_sequence: list[str] | None = None):
        self._response_text = response_text
        self._status_sequence = list(status_sequence or ["ended"])
        self.complete_calls = 0
        self.submit_batch_calls: list[list[BatchCompletionRequest]] = []
        self.poll_batch_calls = 0

    def complete(self, request: CompletionRequest) -> CompletionResult:
        self.complete_calls += 1
        return CompletionResult(text=self._response_text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={}, provider="anthropic")

    def submit_batch(self, requests: list[BatchCompletionRequest]) -> BatchJob:
        self.submit_batch_calls.append(requests)
        status = self._status_sequence.pop(0) if len(self._status_sequence) > 1 else self._status_sequence[0]
        return BatchJob(batch_id="fake-batch-1", status=status)

    def poll_batch(self, batch_id: str) -> BatchJob:
        self.poll_batch_calls += 1
        status = self._status_sequence.pop(0) if len(self._status_sequence) > 1 else self._status_sequence[0]
        return BatchJob(batch_id=batch_id, status=status)

    def fetch_batch_results(self, batch_id: str) -> dict[str, CompletionResult | None]:
        return {
            str(i): CompletionResult(text=self._response_text, model="claude-haiku-4-5", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={}, provider="anthropic")
            for i in range(len(self.submit_batch_calls[0]))
        }


def _seed_security_engineer(project_id: int) -> None:
    with session_scope() as session:
        SqlProjectRepository(session).upsert_specialist(
            SpecialistDefinition(
                id=None, project_id=project_id, key="security-engineer", role="Security Engineer",
                system_prompt_body="Paranoid by default.", is_committee_eligible=True,
            )
        )


def test_run_audit_produces_finding_from_known_vulnerability_without_touching_files(tmp_path: Path, monkeypatch):
    secret_file = tmp_path / "app" / "settings.py"
    secret_file.parent.mkdir(parents=True)
    original_content = 'API_KEY = "sk-testsecret123456"\n'
    secret_file.write_text(original_content, encoding="utf-8")

    project = ensure_project("default")
    with session_scope() as session:
        SqlProjectRepository(session).update_repository_path(project.id, str(tmp_path))
    _seed_security_engineer(project.id)

    provider = CountingAIProvider(FINDING_RESPONSE)
    monkeypatch.setattr("psycortex.application.audit_service.get_ai_provider", lambda: provider)
    # "default" is a shared project reused (and cumulatively seeded with real specialists) across
    # the whole test session by other test modules — pin the roster explicitly so this test's
    # outcome doesn't depend on what else has run before it in the same session.
    monkeypatch.setattr("psycortex.application.audit_service.load_audit_roster", lambda *a, **k: ["security-engineer"])

    run = start_audit_run("default")
    run_audit(run.id)

    with session_scope() as session:
        audits = SqlAuditRepository(session)
        finished = audits.get_run(run.id)
        assert finished.status == StageStatus.COMPLETED
        findings = audits.list_findings_for_run(run.id)

    assert len(findings) == 1
    finding = findings[0]
    assert finding.severity == AuditSeverity.CRITICAL
    assert finding.category == AuditCategory.SECURITY
    assert finding.specialist_key == "security-engineer"
    assert "settings.py" in finding.location

    # The roadmap's own done-criterion: an audit never modifies the repository it scans.
    assert secret_file.read_text(encoding="utf-8") == original_content


def test_run_audit_never_leaks_appsettings_json_secret_into_prompt_or_output(tmp_path: Path, monkeypatch):
    """Secret-hardening pass (2026-08-26): the real internal audit that motivated this test
    sampled a plausible secret out of an appsettings*.json file straight into a specialist prompt.
    A repository with such a file must never have that value appear in any persisted
    SpecialistExecution.prompt_sent or .raw_output, while an ordinary hardcoded-secret file
    elsewhere in the same repo still produces its normal finding (proving this isn't a blanket
    sampling disable)."""
    connection_string_secret = "Server=prod-db;User Id=sa;Password=PlausibleRealSecret123!;"
    (tmp_path / "appsettings.json").write_text(
        f'{{"ConnectionStrings": {{"Default": "{connection_string_secret}"}}}}', encoding="utf-8"
    )
    secret_file = tmp_path / "app" / "settings.py"
    secret_file.parent.mkdir(parents=True)
    secret_file.write_text('API_KEY = "sk-testsecret123456"\n', encoding="utf-8")

    project = ensure_project("default")
    with session_scope() as session:
        SqlProjectRepository(session).update_repository_path(project.id, str(tmp_path))
    _seed_security_engineer(project.id)

    provider = CountingAIProvider(FINDING_RESPONSE)
    monkeypatch.setattr("psycortex.application.audit_service.get_ai_provider", lambda: provider)
    monkeypatch.setattr("psycortex.application.audit_service.load_audit_roster", lambda *a, **k: ["security-engineer"])

    run = start_audit_run("default")
    run_audit(run.id)

    with session_scope() as session:
        finished = SqlAuditRepository(session).get_run(run.id)
        executions = SqlPipelineRepository(session).list_executions_for_audit_run(run.id)

    assert finished.status == StageStatus.COMPLETED
    assert len(executions) == 1
    assert connection_string_secret not in executions[0].prompt_sent
    assert connection_string_secret not in executions[0].raw_output
    assert "appsettings.json" not in executions[0].prompt_sent

    # The ordinary hardcoded-secret file (never covered by the new exclusion patterns) is still
    # sampled and still produces its normal finding — this proves the fix is targeted, not a
    # blanket "stop sampling anything" regression.
    assert "settings.py" in executions[0].prompt_sent


MULTI_FINDING_RESPONSE = """```json
{"findings": [
  {"severity": "critical", "category": "security", "location": "app/settings.py",
   "description": "Hardcoded API key found in source.", "recommendation": "Move to a secret manager.", "confidence": 0.95},
  {"severity": "high", "category": "security", "location": "app/db.py",
   "description": "SQL built via string concatenation.", "recommendation": "Use parameterized queries.", "confidence": 0.8},
  {"severity": "medium", "category": "quality", "location": "app/utils.py",
   "description": "Duplicated validation logic across three handlers.", "recommendation": "Extract a shared validator.", "confidence": 0.6}
]}
```"""


def test_run_audit_generates_a_consolidated_report_document_without_manual_intervention(tmp_path: Path, monkeypatch):
    """ITEM 3: run_audit persisted AuditFinding rows but never produced a document a human could
    read — the report shown in a prior session was a manual write-up, not reproducible. This
    proves the whole path (documentation_service + the vendored docgen engine) runs automatically
    after a completed audit, for a scripted run with 2-3 findings across different severities, with
    zero manual step."""
    (tmp_path / "README.md").write_text("Nothing interesting here.\n", encoding="utf-8")
    project = ensure_project("default")
    with session_scope() as session:
        SqlProjectRepository(session).update_repository_path(project.id, str(tmp_path))
    _seed_security_engineer(project.id)

    provider = CountingAIProvider(MULTI_FINDING_RESPONSE)
    monkeypatch.setattr("psycortex.application.audit_service.get_ai_provider", lambda: provider)
    monkeypatch.setattr("psycortex.application.audit_service.load_audit_roster", lambda *a, **k: ["security-engineer"])

    run = start_audit_run("default")
    run_audit(run.id)

    with session_scope() as session:
        from sqlalchemy import select

        from psycortex.infrastructure.db import models as m

        finished = SqlAuditRepository(session).get_run(run.id)
        findings = SqlAuditRepository(session).list_findings_for_run(run.id)
        # "default" is a shared project reused across every test in this module (and the whole
        # session) — filter by this exact run's slug, not just project+doc_type, so an
        # audit_report document from an earlier/sibling test never gets picked up instead.
        document_row = session.execute(
            select(m.DocumentArtifactModel).where(
                m.DocumentArtifactModel.project_id == project.id,
                m.DocumentArtifactModel.doc_type == "audit_report",
                m.DocumentArtifactModel.title.contains(f"execução #{run.id}"),
            )
        ).scalars().first()

    assert finished.status == StageStatus.COMPLETED
    assert len(findings) == 3

    assert document_row is not None
    assert document_row.demand_id is None  # an audit report is never tied to a Demand
    assert str(run.id) in document_row.title
    assert "settings.py" in document_row.source_markdown
    assert "db.py" in document_row.source_markdown
    assert "utils.py" in document_row.source_markdown
    # pt-BR since ADR-0025 (all generated document/prompt text is Portuguese):
    assert "Crítico" in document_row.source_markdown
    assert "Alto" in document_row.source_markdown
    assert "Médio" in document_row.source_markdown

    assert "html" in document_row.rendered_formats
    assert Path(document_row.rendered_formats["html"]).exists()
    assert "markdown" in document_row.rendered_formats
    assert Path(document_row.rendered_formats["markdown"]).exists()


def test_run_audit_report_rendering_failure_never_flips_a_completed_run_to_failed(tmp_path: Path, monkeypatch):
    """Same non-fatal contract as pipeline_orchestrator._run_documentation_stage: the findings
    themselves are the audit's real output — a broken/missing template must never undo an
    already-successful run."""
    (tmp_path / "README.md").write_text("Nothing interesting here.\n", encoding="utf-8")
    project = ensure_project("default")
    with session_scope() as session:
        SqlProjectRepository(session).update_repository_path(project.id, str(tmp_path))
    _seed_security_engineer(project.id)

    provider = CountingAIProvider(FINDING_RESPONSE)
    monkeypatch.setattr("psycortex.application.audit_service.get_ai_provider", lambda: provider)
    monkeypatch.setattr("psycortex.application.audit_service.load_audit_roster", lambda *a, **k: ["security-engineer"])
    monkeypatch.setattr(
        "psycortex.application.audit_service.documentation_service.generate_audit_report_document",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("simulated template failure")),
    )

    run = start_audit_run("default")
    run_audit(run.id)

    with session_scope() as session:
        finished = SqlAuditRepository(session).get_run(run.id)
        findings = SqlAuditRepository(session).list_findings_for_run(run.id)

    assert finished.status == StageStatus.COMPLETED  # never flipped to FAILED by the report step
    assert not finished.error
    assert len(findings) == 1  # the actual audit output survives regardless


def test_run_audit_fails_explicitly_when_repository_path_unconfigured(monkeypatch):
    slug = f"audit-unconfigured-{uuid.uuid4().hex[:8]}"
    project = ensure_project(slug)  # repository_path defaults to None

    provider = CountingAIProvider(FINDING_RESPONSE)
    monkeypatch.setattr("psycortex.application.audit_service.get_ai_provider", lambda: provider)

    run = start_audit_run(slug)
    run_audit(run.id)

    with session_scope() as session:
        finished = SqlAuditRepository(session).get_run(run.id)

    assert finished.status == StageStatus.FAILED
    assert finished.error
    assert provider.calls == 0  # never convenes specialists against an unconfigured repository


def test_run_audit_completes_with_zero_findings_when_specialist_output_is_unparseable(tmp_path: Path, monkeypatch):
    (tmp_path / "README.md").write_text("Nothing interesting here.\n", encoding="utf-8")

    project = ensure_project("default")
    with session_scope() as session:
        SqlProjectRepository(session).update_repository_path(project.id, str(tmp_path))
    _seed_security_engineer(project.id)

    provider = CountingAIProvider("I cannot help with that request.")
    monkeypatch.setattr("psycortex.application.audit_service.get_ai_provider", lambda: provider)
    monkeypatch.setattr("psycortex.application.audit_service.load_audit_roster", lambda *a, **k: ["security-engineer"])

    run = start_audit_run("default")
    run_audit(run.id)

    detail = get_audit_run_detail(run.id, project.id)
    assert detail["run"].status == StageStatus.COMPLETED
    assert detail["findings"] == []
    assert provider.calls == 1  # the specialist was still called; only its output was unusable


@pytest.mark.skipif(subprocess.run(["git", "--version"], capture_output=True).returncode != 0, reason="git not available")
def test_run_audit_resolves_a_github_repo_project_end_to_end(tmp_path: Path, monkeypatch):
    """Módulo 14 (Integrações, ADR-0014): a project configured with github_repo (not
    repository_path) must reach the same audit outcome as a local-path project — proving
    RepositorySource threads all the way through run_audit into ContextEngine/file_sampler
    without either of them changing. Uses a real local git repo standing in for "origin"; no
    network/real GitHub access."""
    origin = tmp_path / "origin"
    origin.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=origin, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=origin, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=origin, check=True)
    secret_file = origin / "app" / "settings.py"
    secret_file.parent.mkdir()
    secret_file.write_text('API_KEY = "sk-testsecret123456"\n', encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=origin, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial commit"], cwd=origin, check=True)

    # A dedicated slug, not "default" — "default" is a shared project reused across every test
    # module in this session; leaving github_repo set on it would silently take precedence over
    # every other test's repository_path from that point on (github_repo wins per RepositorySource's
    # own precedence rule), breaking unrelated tests that never touch GitHub at all.
    slug = f"audit-github-{uuid.uuid4().hex[:8]}"
    project = ensure_project(slug)
    with session_scope() as session:
        SqlProjectRepository(session).update_github_repo(project.id, "origin")
    project.github_repo = "origin"  # keep this in-test snapshot in sync with what was just persisted
    _seed_security_engineer(project.id)

    repository_source = GitBackedRepositorySource(cache_dir=tmp_path / "cache", url_template=str(tmp_path) + "/{repo}")
    monkeypatch.setattr("psycortex.application.audit_service.get_repository_source", lambda: repository_source)
    provider = CountingAIProvider(FINDING_RESPONSE)
    monkeypatch.setattr("psycortex.application.audit_service.get_ai_provider", lambda: provider)
    monkeypatch.setattr("psycortex.application.audit_service.load_audit_roster", lambda *a, **k: ["security-engineer"])

    run = start_audit_run(slug)
    run_audit(run.id)

    with session_scope() as session:
        audits = SqlAuditRepository(session)
        finished = audits.get_run(run.id)
        findings = audits.list_findings_for_run(run.id)

    assert finished.status == StageStatus.COMPLETED
    assert len(findings) == 1
    assert "settings.py" in findings[0].location
    # The audit reads the CLONED checkout (not `origin`) — confirm that copy is real and untouched.
    cloned_secret_file = repository_source.fetch_local_path(project) / "app" / "settings.py"
    assert cloned_secret_file.read_text(encoding="utf-8") == 'API_KEY = "sk-testsecret123456"\n'


def test_run_audit_uses_batch_api_when_provider_supports_it(tmp_path: Path, monkeypatch):
    """AI cost-orchestration Etapa E (ADR-0021): a provider implementing BatchAIProvider must
    take the batch path — one submit_batch call for the whole roster, zero synchronous complete()
    calls, every resulting SpecialistExecution marked via_batch=True."""
    (tmp_path / "README.md").write_text("Nothing interesting here.\n", encoding="utf-8")
    project = ensure_project("default")
    with session_scope() as session:
        SqlProjectRepository(session).update_repository_path(project.id, str(tmp_path))
    _seed_security_engineer(project.id)

    provider = CountingBatchAIProvider(FINDING_RESPONSE)
    monkeypatch.setattr("psycortex.application.audit_service.get_ai_provider", lambda: provider)
    monkeypatch.setattr("psycortex.application.audit_service.load_audit_roster", lambda *a, **k: ["security-engineer"])

    run = start_audit_run("default")
    run_audit(run.id)

    assert provider.complete_calls == 0
    assert len(provider.submit_batch_calls) == 1
    assert len(provider.submit_batch_calls[0]) == 1  # one roster member

    with session_scope() as session:
        executions = SqlPipelineRepository(session).list_executions_for_audit_run(run.id)
    assert len(executions) == 1
    assert executions[0].via_batch is True
    assert executions[0].status == StageStatus.COMPLETED


def test_run_audit_falls_back_to_synchronous_when_batch_times_out(tmp_path: Path, monkeypatch):
    """A batch that never reaches "ended" within the configured timeout must never leave the
    audit stuck — run_audit falls back to execute_and_persist per roster member instead."""
    (tmp_path / "README.md").write_text("Nothing interesting here.\n", encoding="utf-8")
    project = ensure_project("default")
    with session_scope() as session:
        SqlProjectRepository(session).update_repository_path(project.id, str(tmp_path))
    _seed_security_engineer(project.id)

    # Always reports "in_progress" — the batch never completes within any timeout.
    provider = CountingBatchAIProvider(FINDING_RESPONSE, status_sequence=["in_progress"])
    monkeypatch.setattr("psycortex.application.audit_service.get_ai_provider", lambda: provider)
    monkeypatch.setattr("psycortex.application.audit_service.load_audit_roster", lambda *a, **k: ["security-engineer"])
    monkeypatch.setattr(
        "psycortex.application.audit_service.get_settings",
        lambda: Settings(audit_batch_poll_interval_seconds=0.01, audit_batch_poll_timeout_seconds=0.05),
    )

    run = start_audit_run("default")
    run_audit(run.id)

    assert len(provider.submit_batch_calls) == 1  # batch was attempted
    assert provider.complete_calls == 1  # ...but fell back to sync for the one roster member

    with session_scope() as session:
        executions = SqlPipelineRepository(session).list_executions_for_audit_run(run.id)
    assert len(executions) == 1
    assert executions[0].via_batch is False
    assert executions[0].status == StageStatus.COMPLETED


def test_run_audit_uses_synchronous_path_when_provider_has_no_batch_support(tmp_path: Path, monkeypatch):
    """CountingAIProvider (used by every other test in this file) doesn't implement
    BatchAIProvider at all — confirms the isinstance gate correctly skips straight to sync,
    same as before this Etapa existed."""
    (tmp_path / "README.md").write_text("Nothing interesting here.\n", encoding="utf-8")
    project = ensure_project("default")
    with session_scope() as session:
        SqlProjectRepository(session).update_repository_path(project.id, str(tmp_path))
    _seed_security_engineer(project.id)

    provider = CountingAIProvider(FINDING_RESPONSE)
    monkeypatch.setattr("psycortex.application.audit_service.get_ai_provider", lambda: provider)
    monkeypatch.setattr("psycortex.application.audit_service.load_audit_roster", lambda *a, **k: ["security-engineer"])

    run = start_audit_run("default")
    run_audit(run.id)

    assert provider.calls == 1
    with session_scope() as session:
        executions = SqlPipelineRepository(session).list_executions_for_audit_run(run.id)
    assert executions[0].via_batch is False


def test_compute_audit_cost_summary_reports_missed_savings_for_synchronous_calls(tmp_path: Path, monkeypatch):
    """AI cost-orchestration Etapa E (ADR-0021): a synchronous call for a model with a real batch
    price configured (claude-haiku-4-5, from the shipped model_pricing.yaml) must show up as
    missed savings; a batch call for the same model must not."""
    (tmp_path / "README.md").write_text("Nothing interesting here.\n", encoding="utf-8")
    project = ensure_project("default")
    with session_scope() as session:
        SqlProjectRepository(session).update_repository_path(project.id, str(tmp_path))
    _seed_security_engineer(project.id)

    class HaikuAIProvider:
        def __init__(self):
            self.calls = 0

        def complete(self, request: CompletionRequest) -> CompletionResult:
            self.calls += 1
            return CompletionResult(text=FINDING_RESPONSE, model="claude-haiku-4-5", stop_reason="end_turn", usage={"input_tokens": 1_000_000, "output_tokens": 1_000_000}, raw_response={}, provider="anthropic")

    provider = HaikuAIProvider()
    monkeypatch.setattr("psycortex.application.audit_service.get_ai_provider", lambda: provider)
    monkeypatch.setattr("psycortex.application.audit_service.load_audit_roster", lambda *a, **k: ["security-engineer"])

    run = start_audit_run("default")
    run_audit(run.id)

    summary = compute_audit_cost_summary(run.id)

    assert summary.priced_call_count == 1
    assert summary.sync_call_count == 1
    assert summary.batch_call_count == 0
    assert summary.actual_cost_usd > summary.potential_batch_cost_usd
    assert summary.missed_batch_savings_usd > 0
    assert summary.missed_batch_savings_usd == summary.actual_cost_usd - summary.potential_batch_cost_usd
