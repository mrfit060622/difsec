"""PLANO-DIFSEC E1: review baseline recording and the golden set (matching, candidate heuristics,
and the reproducibility of `difsec golden run` in deterministic mode).

Never touches the real database: every test that needs one gets a throwaway SQLite DB, with the
`difsec` schema mapped away (SQLite has no schemas) and the repository provider swapped in.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from psycortex.application import golden_set_service as golden
from psycortex.application import review_baseline_service as baseline
from psycortex.domain.difsec import GoldenCase, GoldenExpected, ReportedFinding
from psycortex.domain.enums import CommitteeVerdict
from psycortex.infrastructure.db import models as m
from psycortex.infrastructure.db.base import Base
from psycortex.infrastructure.db.difsec_models import DifSecBase
from psycortex.infrastructure.db.repository_provider import SqlRepositoryProvider
from psycortex.infrastructure.vcs.git_history import parse_unified_diff

requires_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


@pytest.fixture
def sqlite_repos(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    ).execution_options(schema_translate_map={"difsec": None})
    Base.metadata.create_all(engine)
    DifSecBase.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    class _Provider(SqlRepositoryProvider):
        def __enter__(self):
            self._session = factory()
            return self

    for module in (baseline, golden):
        monkeypatch.setattr(module, "get_repository_provider", _Provider)
    return factory


# --- Baseline --------------------------------------------------------------------------------

def test_decision_mapping_follows_the_committee_verdict():
    assert baseline.map_decision(CommitteeVerdict.REPROVADO) == "REPROVADA"
    assert baseline.map_decision(CommitteeVerdict.NECESSITA_AJUSTES) == "REPROVADA"
    assert baseline.map_decision(CommitteeVerdict.RODADA_INCOMPLETA) == "REPROVADA"
    assert baseline.map_decision(CommitteeVerdict.APROVADO_COM_RECOMENDACOES) == "APROVADA COM COMENTARIOS"
    assert baseline.map_decision(CommitteeVerdict.APROVADO) == "APROVADA"
    assert baseline.map_decision(CommitteeVerdict.SEM_IMPACTO) == "APROVADA"


def test_input_tokens_include_cache_writes_and_reads():
    assert baseline.input_tokens({"input_tokens": 2, "cache_write_tokens": 68045, "cache_read_tokens": 4910}) == 72957
    assert baseline.input_tokens({}) == 0


def _seed_review(session_factory, *, verdict: str, change_types: list[str], usage: list[dict], external_key: str | None = None) -> int:
    t0 = datetime(2026, 10, 14, 15, 0, 0)
    with session_factory() as s:
        project = m.ProjectModel(slug="p", name="P")
        s.add(project)
        s.flush()
        demand = m.DemandModel(
            project_id=project.id, title="Revisão de código: x → y", description="", status="completed",
            analyzed_commit="9e0e660c0c6617560edcd7899398417439748f2f", external_reference_key=external_key,
            external_reference={"system": "azure_devops", "work_item_ids": [39059]} if external_key else None,
        )
        s.add(demand)
        s.flush()
        run = m.PipelineRunModel(demand_id=demand.id, started_at=t0, finished_at=t0 + timedelta(minutes=30), status="completed")
        s.add(run)
        s.flush()
        specialist_stage = m.PipelineStageModel(
            pipeline_run_id=run.id, stage_type="specialist_execution", started_at=t0, finished_at=t0 + timedelta(minutes=8),
        )
        committee_stage = m.PipelineStageModel(
            pipeline_run_id=run.id, stage_type="committee", round_number=1,
            started_at=t0 + timedelta(minutes=8), finished_at=t0 + timedelta(minutes=12),
        )
        s.add_all([specialist_stage, committee_stage])
        s.flush()
        for i, u in enumerate(usage):
            stage = specialist_stage if i % 2 == 0 else committee_stage
            s.add(m.SpecialistExecutionModel(
                pipeline_stage_id=stage.id, specialist_key_snapshot=f"spec{i}", prompt_sent="", raw_output="",
                model_used="claude-sonnet-5", started_at=t0, finished_at=t0 + timedelta(seconds=90), status="completed", usage_json=u,
            ))
        s.add(m.CommitteeDecisionModel(
            pipeline_run_id=run.id, round_number=1, change_types=change_types, consolidated_verdict=verdict, summary="",
        ))
        s.commit()
        return demand.id


def test_a_decided_review_is_recorded_with_tokens_duration_model_and_decision(sqlite_repos):
    demand_id = _seed_review(
        sqlite_repos, verdict="necessita_ajustes", change_types=["git_diff_review", "database_change"],
        usage=[{"input_tokens": 2, "output_tokens": 100, "cache_write_tokens": 1000, "cache_read_tokens": 10},
               {"input_tokens": 5, "output_tokens": 50}],
    )

    execucao_id = baseline.record_review_execution(demand_id)

    with sqlite_repos() as s:
        from psycortex.infrastructure.db.difsec_repository import SqlDifSecRepository
        [record] = SqlDifSecRepository(s).list_review_executions()
    assert record.execucao_id == execucao_id
    # E6 (tech lead, 2026-10-24): Decisao is the rules' technical recommendation; the committee's
    # "necessita_ajustes" no longer turns into REPROVADA — the AI never rejects, a human decides.
    assert record.decisao == "APROVADA"
    assert record.decisao_humana is None
    assert record.commit_hash == "9e0e660c0c6617560edcd7899398417439748f2f"
    assert record.pr_id == f"demanda-{demand_id}"
    # Until the committee decided (minute 12), not until the run finished (minute 30).
    assert record.duracao_ms == 12 * 60 * 1000
    assert [(a.modelo, a.tokens_entrada, a.tokens_saida, a.duracao_ms) for a in record.agentes] == [
        ("claude-sonnet-5", 1012, 100, 90_000), ("claude-sonnet-5", 5, 50, 90_000),
    ]


def test_recording_twice_replaces_instead_of_duplicating(sqlite_repos):
    demand_id = _seed_review(sqlite_repos, verdict="aprovado", change_types=["git_diff_review"], usage=[{"output_tokens": 1}])
    baseline.record_review_execution(demand_id)
    baseline.record_review_execution(demand_id)
    assert baseline.compute_baseline().reviews == 1


def test_a_demand_that_is_not_a_code_review_is_not_recorded(sqlite_repos):
    demand_id = _seed_review(sqlite_repos, verdict="aprovado", change_types=["code_change"], usage=[])
    assert baseline.record_review_execution(demand_id) is None


def test_baseline_counts_a_pr_held_for_a_human_as_blocked(sqlite_repos):
    _seed_review(sqlite_repos, verdict="aprovado_com_recomendacoes", change_types=["git_diff_review"],
                 usage=[{"input_tokens": 10, "output_tokens": 10}])
    baseline.backfill_review_executions()
    result = baseline.compute_baseline()
    assert result.reviews == 1
    assert result.percentual_bloqueados == 100.0
    assert result.tokens_medios_por_pr == 20
    # E6: Decisao is the rules' technical recommendation; the committee's verdict no longer feeds it.
    assert result.por_decisao == {"APROVADA": 1}


def test_recording_failure_never_raises(monkeypatch):
    def boom(_demand_id):
        raise RuntimeError("db down")

    warnings = []
    monkeypatch.setattr(baseline, "record_review_execution", boom)
    monkeypatch.setattr(baseline, "record_system_warning", lambda *a, **k: warnings.append(a))
    baseline.record_review_execution_safely(1, 1)
    assert warnings and "db down" in warnings[0][1]


# --- Matching --------------------------------------------------------------------------------

def _expected(**kw) -> GoldenExpected:
    return GoldenExpected(**{"arquivo": "BancoDeDados/Procs/usp_X.sql", "descricao": "x", **kw})


def test_matching_requires_same_file_and_nearby_line_and_same_rule():
    e = _expected(regra_id="OBR-01", linha=42)
    assert golden.finding_matches(e, ReportedFinding("regra", "bancodedados\\procs\\usp_x.sql", "x", "OBR-01", 45))
    assert not golden.finding_matches(e, ReportedFinding("regra", "BancoDeDados/Procs/usp_X.sql", "x", "OBR-01", 60))
    assert not golden.finding_matches(e, ReportedFinding("regra", "BancoDeDados/Procs/usp_X.sql", "x", "OBR-02", 42))
    assert not golden.finding_matches(e, ReportedFinding("regra", "BancoDeDados/Procs/usp_Y.sql", "x", "OBR-01", 42))
    # An AI finding (no rule) on the right place counts for a rule expectation.
    assert golden.finding_matches(e, ReportedFinding("ia", "Procs/usp_X.sql", "transação sem try", None, None))


def test_recall_and_precision_over_cases():
    case = GoldenCase("1", "a", "b", "segredo", "d", esperados=[_expected(linha=10), _expected(arquivo="web.config", linha=3)], caso_id=1)
    reported = [ReportedFinding("regra", "BancoDeDados/Procs/usp_X.sql", "s", "SEGREDO", 11),
                ReportedFinding("ia", "outro.cs", "ruído")]
    result = golden.score_case(case, reported, "deterministico")
    assert (result.esperados, result.esperados_encontrados, result.reportados, result.reportados_corretos) == (2, 1, 2, 1)
    assert golden.summarize([result]) == (Decimal("0.5000"), Decimal("0.5000"))


def test_nothing_reported_is_full_precision_not_zero():
    case = GoldenCase("1", "a", "b", "segredo", "d", esperados=[_expected()], caso_id=1)
    assert golden.summarize([golden.score_case(case, [], "deterministico")]) == (Decimal("0.0000"), Decimal("1.0000"))


# --- Candidate heuristics --------------------------------------------------------------------

_PADRAO_ANEXO_A = """CREATE OR ALTER PROCEDURE dbo.usp_Exemplo
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    BEGIN TRY
        BEGIN TRANSACTION;
        COMMIT TRANSACTION;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0
            ROLLBACK TRANSACTION;
        THROW;
    END CATCH
END
"""


def test_anexo_a_pattern_has_no_transaction_problem():
    assert golden.sql_transaction_problems(_PADRAO_ANEXO_A) == []


def test_transaction_without_any_try():
    sql = "CREATE PROCEDURE dbo.p AS\nBEGIN\n  BEGIN TRAN\n  UPDATE t SET a = 1\n  COMMIT\nEND\n"
    assert golden.sql_transaction_problems(sql) == [("transacao_sem_try", 3)]


def test_transaction_before_the_try_and_catch_without_rollback():
    before_try = "ALTER PROCEDURE dbo.p AS\nBEGIN TRANSACTION\nBEGIN TRY\n COMMIT\nEND TRY\nBEGIN CATCH\n ROLLBACK\nEND CATCH\n"
    assert golden.sql_transaction_problems(before_try) == [("transacao_sem_try", 2)]
    no_rollback = "CREATE PROC dbo.p AS\nBEGIN TRY\n BEGIN TRAN\n COMMIT\nEND TRY\nBEGIN CATCH\n SELECT ERROR_MESSAGE()\nEND CATCH\n"
    assert golden.sql_transaction_problems(no_rollback) == [("catch_sem_rollback", 3)]


def test_two_transactions_only_one_protected_and_commented_out_code_ignored():
    sql = (
        "CREATE PROCEDURE dbo.p AS\n"
        "BEGIN TRY\n BEGIN TRAN\n COMMIT\nEND TRY\nBEGIN CATCH\n ROLLBACK\nEND CATCH\n"
        "-- BEGIN TRAN (comentado)\n"
        "BEGIN TRAN\nCOMMIT\n"
    )
    assert golden.sql_transaction_problems(sql) == [("transacao_sem_try", 10)]


def test_triggers_and_loose_scripts_are_not_procedures():
    assert golden.sql_transaction_problems("CREATE TRIGGER tr ON t AFTER INSERT AS\nBEGIN TRAN\nCOMMIT\n") == []
    assert golden.sql_transaction_problems("BEGIN TRAN\nUPDATE t SET a = 1\nCOMMIT\n") == []


def test_unified_diff_parsing_keeps_new_side_line_numbers():
    diff = (
        "diff --git a/x.sql b/x.sql\nindex 1..2 100644\n--- a/x.sql\n+++ b/x.sql\n"
        "@@ -10,0 +11,2 @@\n+linha onze\n+linha doze\n"
        "diff --git a/novo.cs b/novo.cs\nnew file mode 100644\n--- /dev/null\n+++ b/novo.cs\n@@ -0,0 +1 @@\n+class A {}\n"
    )
    [sql, cs] = parse_unified_diff(diff)
    assert sql.path == "x.sql" and sql.added_lines == {11: "linha onze", 12: "linha doze"} and not sql.added_file
    assert cs.path == "novo.cs" and cs.added_file and cs.added_lines == {1: "class A {}"}


# --- End to end: import + deterministic run, twice ------------------------------------------

def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@requires_git
def test_golden_run_is_reproducible_in_deterministic_mode(sqlite_repos, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "web.config").write_text("<configuration>\n</configuration>\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "web.config").write_text(
        '<configuration>\n<add name="db" connectionString="Server=prod;User Id=sa;Password=Sup3rS3cret!;" />\n</configuration>\n',
        encoding="utf-8",
    )
    _git(repo, "commit", "-qam", "#123 adiciona conexão")
    head = _git(repo, "rev-parse", "HEAD")

    cases_file = tmp_path / "casos.json"
    cases_file.write_text(json.dumps({"casos": [
        {"pr_origem_id": "123", "commit_base": base[:10], "commit_head": head[:10], "categoria": "segredo",
         "descricao": "senha no web.config", "esperados": [{"arquivo": "web.config", "linha": 2, "descricao": "senha", "regra_id": None}]},
        {"incluir": False, "pr_origem_id": "9", "commit_base": base, "commit_head": head, "categoria": "segredo",
         "descricao": "descartado na curadoria", "esperados": [{"arquivo": "x", "descricao": "x"}]},
    ]}), encoding="utf-8")
    assert golden.import_cases(repo, golden.load_cases_file(cases_file)) == (1, 0)
    assert golden.import_cases(repo, golden.load_cases_file(cases_file)) == (0, 1)

    first = golden.run_golden_set(repo, "deterministico", "teste")
    second = golden.run_golden_set(repo, "deterministico", "teste")

    assert (first.recall, first.precisao) == (Decimal("1.0000"), Decimal("1.0000"))
    assert first.resultados[0].achados[0].regra_id == golden.SECRET_RULE_ID
    with sqlite_repos() as s:
        from psycortex.infrastructure.db.difsec_repository import SqlDifSecRepository
        repo_d = SqlDifSecRepository(s)
        assert golden.compare_runs(
            repo_d.list_golden_results(first.golden_execucao_id), repo_d.list_golden_results(second.golden_execucao_id)
        ) == []


def test_full_mode_needs_a_project(sqlite_repos, tmp_path):
    with pytest.raises(ValueError, match="projeto"):
        golden.run_golden_set(tmp_path, "completo", "teste", project_slug=None)


def test_full_mode_review_without_a_verdict_is_an_error_not_a_miss(sqlite_repos, monkeypatch):
    from types import SimpleNamespace

    from psycortex.application import code_review_service, demand_service

    demand_id = _seed_review(sqlite_repos, verdict="rodada_incompleta", change_types=["git_diff_review"], usage=[{}])
    monkeypatch.setattr(code_review_service, "submit_git_diff_review", lambda *a: SimpleNamespace(id=demand_id))
    monkeypatch.setattr(demand_service, "run_pipeline_for_demand", lambda _id: None)
    case = GoldenCase(caso_id=1, pr_origem_id="1", commit_base="a", commit_head="b", categoria="segredo", descricao="")
    with pytest.raises(RuntimeError, match="veredito"):
        golden.run_full_review("p", case)


def test_literal_assignment_scan_tolerates_empty_diff_lines():
    from psycortex.application.review_material_service import _new_literal_assignments

    assert isinstance(_new_literal_assignments("diff --git a/x b/x\n\n+timeout = 30\n"), list)
