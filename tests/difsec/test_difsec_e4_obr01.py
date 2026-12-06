"""PLANO-DIFSEC E4: OBR-01, "Procedure com transação exige TRY/CATCH e ROLLBACK".

Covers the acceptance criteria and the limits of static analysis the tech lead asked for:
several transactions, nested TRY/CATCH, conditional ROLLBACK, dynamic SQL and false positives —
each test checking both the classification (situation) and the effect (severity from the
catalog: bloqueante / divida / aviso). Plus the suppression attempt and the legacy sweep
(idempotent, traceable, ExecucaoId NULL, never touching a review).

Runs the real parsing sidecar; never touches the real database or the LegacyApp checkout.
"""

from __future__ import annotations

import csv
import shutil
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from psycortex.application import diff_analysis_service as analysis
from psycortex.application import legacy_sweep_service as sweep
from psycortex.application import rule_catalog_service as catalog
from psycortex.application.rules.obr01_transacao import ObrigatoriaTransacaoTryCatch
from psycortex.domain.rule_catalog import AnalysisContext, Rule
from psycortex.infrastructure.db import catalog_seed_e2 as seed
from psycortex.infrastructure.db import models as m
from psycortex.infrastructure.db.base import Base
from psycortex.infrastructure.db.difsec_models import AchadoModel, DifSecBase, ExecucaoReviewModel
from psycortex.infrastructure.db import repository_provider
from psycortex.infrastructure.db.repository_provider import SqlRepositoryProvider
from psycortex.infrastructure.db.rule_catalog_repository import SqlRuleCatalogRepository
from psycortex.infrastructure.parsing.analyzer_sidecar import analyzer_path

pytestmark = [
    pytest.mark.skipif(shutil.which("git") is None, reason="git não está no PATH"),
    pytest.mark.skipif(
        shutil.which("dotnet") is None or not analyzer_path().is_file(),
        reason="sidecar não compilado (dotnet publish -c Release -o sidecar/bin)",
    ),
]

IGNORED = ["*.Designer.cs", "*.resx", "bin/", "obj/"]


def _rule(**changes) -> Rule:
    rule = Rule.from_json(next(r for r in seed.RULES if r["id"] == "OBR-01"))
    rule.versao = 1
    for key, value in changes.items():
        setattr(rule, key, value)
    return rule


def _findings(sql: str, rule: Rule | None = None) -> list[tuple[str, str, int]]:
    """(situação, severidade, linha) of every finding on `sql` as a brand-new file."""
    contexto = analysis.analyze_snippet("db/p.sql", sql)
    return [(f.situacao, f.severidade, f.linha) for f in catalog.apply_rule(rule or _rule(), contexto)]


def _situations(sql: str, rule: Rule | None = None) -> list[str]:
    return [s for s, _, _ in _findings(sql, rule)]


# The Anexo A pattern, the reference "no findings" procedure.
PADRAO = """CREATE OR ALTER PROCEDURE dbo.usp_Exemplo
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    BEGIN TRY
        BEGIN TRANSACTION;
        UPDATE dbo.T SET A = 1;
        COMMIT TRANSACTION;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0
            ROLLBACK TRANSACTION;

        THROW;
    END CATCH
END
"""


def _proc(body: str, name: str = "dbo.p", xact_abort: bool = True) -> str:
    """A procedure with `body` inside; SET XACT_ABORT ON unless told otherwise, so only what the
    test is about can produce a finding."""
    prefix = "    SET XACT_ABORT ON;\n" if xact_abort else ""
    return f"CREATE PROCEDURE {name}\nAS\nBEGIN\n{prefix}{body}END\n"


CATCH_OK = "    BEGIN CATCH\n        IF @@TRANCOUNT > 0 ROLLBACK;\n        THROW;\n    END CATCH\n"


# --- Criterion 3: the Anexo A pattern passes with no findings ---------------------------------

def test_the_anexo_a_pattern_has_no_findings():
    assert _findings(PADRAO) == []


def test_the_seeded_examples_validate_against_the_real_checker():
    result = catalog.validate_examples(_rule())
    assert result.verificado and result.aprovada, [(e.descricao, e.detalhe) for e in result.exemplos if not e.passou]
    assert len(result.exemplos) == 5


# --- Criterion 1: a new procedure with BEGIN TRAN outside TRY is rejected ---------------------

def test_begin_tran_with_no_try_catch_at_all_is_blocking():
    sql = _proc("    BEGIN TRAN;\n    UPDATE dbo.T SET A = 1;\n    COMMIT;\n")
    assert _findings(sql) == [("elemento_novo", "bloqueante", 5)]


def test_begin_tran_before_begin_try_is_blocking():
    # The real LegacyApp debt (6 procedures): the transaction opens one line above the TRY.
    sql = _proc("    BEGIN TRAN\n    BEGIN TRY\n        UPDATE dbo.T SET A = 1;\n        COMMIT;\n    END TRY\n" + CATCH_OK)
    assert _findings(sql) == [("elemento_novo", "bloqueante", 5)]


def test_begin_tran_in_the_catch_block_is_outside_try():
    sql = _proc(
        "    BEGIN TRY\n        UPDATE dbo.T SET A = 1;\n    END TRY\n"
        "    BEGIN CATCH\n        BEGIN TRAN;\n        INSERT dbo.LOG VALUES (1);\n        COMMIT;\n    END CATCH\n"
    )
    assert ("elemento_novo", "bloqueante", 9) in _findings(sql)


# --- Criterion 2: CATCH without ROLLBACK is rejected ------------------------------------------

def test_catch_without_rollback_is_blocking():
    sql = _proc(
        "    BEGIN TRY\n        BEGIN TRAN;\n        UPDATE dbo.T SET A = 1;\n        COMMIT;\n    END TRY\n"
        "    BEGIN CATCH\n        SELECT ERROR_MESSAGE();\n    END CATCH\n"
    )
    assert _findings(sql) == [("elemento_novo", "bloqueante", 6)]


def test_an_empty_catch_is_a_catch_without_rollback():
    sql = _proc("    BEGIN TRY\n        BEGIN TRAN;\n        COMMIT;\n    END TRY\n    BEGIN CATCH\n    END CATCH\n")
    assert _findings(sql) == [("elemento_novo", "bloqueante", 6)]


# --- Several transactions ---------------------------------------------------------------------

def test_two_transactions_one_protected_one_not_reports_only_the_unprotected_one():
    sql = _proc(
        "    BEGIN TRY\n        BEGIN TRAN;\n        UPDATE dbo.T SET A = 1;\n        COMMIT;\n    END TRY\n" + CATCH_OK
        + "    BEGIN TRAN;\n    UPDATE dbo.T SET A = 2;\n    COMMIT;\n"
    )
    assert _findings(sql) == [("elemento_novo", "bloqueante", 14)]


def test_two_transactions_in_the_same_protected_try_have_no_findings():
    sql = _proc(
        "    BEGIN TRY\n        BEGIN TRAN;\n        UPDATE dbo.T SET A = 1;\n        COMMIT;\n"
        "        BEGIN TRANSACTION;\n        UPDATE dbo.T SET A = 2;\n        COMMIT;\n    END TRY\n" + CATCH_OK
    )
    assert _findings(sql) == []


def test_two_unprotected_transactions_are_two_findings():
    sql = _proc("    BEGIN TRAN;\n    COMMIT;\n    BEGIN TRAN;\n    COMMIT;\n")
    assert _findings(sql) == [("elemento_novo", "bloqueante", 5), ("elemento_novo", "bloqueante", 7)]


# --- Nested TRY/CATCH -------------------------------------------------------------------------

def test_an_outer_catch_with_rollback_protects_a_transaction_of_an_inner_try():
    sql = _proc(
        "    BEGIN TRY\n"
        "        BEGIN TRY\n            BEGIN TRAN;\n            UPDATE dbo.T SET A = 1;\n            COMMIT;\n        END TRY\n"
        "        BEGIN CATCH\n            PRINT 'interno';\n            THROW;\n        END CATCH\n"
        "    END TRY\n" + CATCH_OK
    )
    assert _findings(sql) == []


def test_an_inner_catch_with_rollback_protects_even_if_the_outer_one_does_not_roll_back():
    sql = _proc(
        "    BEGIN TRY\n"
        "        BEGIN TRY\n            BEGIN TRAN;\n            COMMIT;\n        END TRY\n" + CATCH_OK.replace("    ", "        ", 1)
        + "    END TRY\n    BEGIN CATCH\n        PRINT 'externo';\n        THROW;\n    END CATCH\n"
    )
    assert _findings(sql) == []


def test_nested_catches_none_rolling_back_is_blocking():
    sql = _proc(
        "    BEGIN TRY\n"
        "        BEGIN TRY\n            BEGIN TRAN;\n            COMMIT;\n        END TRY\n"
        "        BEGIN CATCH\n            THROW;\n        END CATCH\n"
        "    END TRY\n    BEGIN CATCH\n        THROW;\n    END CATCH\n"
    )
    assert _findings(sql) == [("elemento_novo", "bloqueante", 7)]


# --- Conditional ROLLBACK ---------------------------------------------------------------------

def test_rollback_under_if_trancount_counts_and_needs_no_recommendation():
    sql = _proc("    BEGIN TRY\n        BEGIN TRAN;\n        COMMIT;\n    END TRY\n" + CATCH_OK)
    assert _findings(sql) == []


def test_rollback_under_if_xact_state_is_also_a_guarded_rollback():
    catch = "    BEGIN CATCH\n        IF XACT_STATE() <> 0\n        BEGIN\n            ROLLBACK TRANSACTION;\n        END\n        THROW;\n    END CATCH\n"
    assert _findings(_proc("    BEGIN TRY\n        BEGIN TRAN;\n        COMMIT;\n    END TRY\n" + catch)) == []


def test_rollback_under_an_unrelated_if_protects_but_recommends_the_guard():
    catch = "    BEGIN CATCH\n        IF @erro = 1\n            ROLLBACK;\n        THROW;\n    END CATCH\n"
    sql = _proc("    DECLARE @erro INT = 1;\n    BEGIN TRY\n        BEGIN TRAN;\n        COMMIT;\n    END TRY\n" + catch)
    assert _findings(sql) == [("recomendacao", "aviso", 10)]


# --- Criterion 4: missing THROW, XACT_ABORT or the guard -> aviso, never a rejection ----------

def test_missing_throw_xact_abort_and_guard_are_only_warnings():
    catch = "    BEGIN CATCH\n        ROLLBACK;\n    END CATCH\n"
    sql = _proc("    BEGIN TRY\n        BEGIN TRAN;\n        COMMIT;\n    END TRY\n" + catch, xact_abort=False)
    found = _findings(sql)
    assert sorted(found) == [("recomendacao", "aviso", 1), ("recomendacao", "aviso", 8), ("recomendacao", "aviso", 8)]
    assert all(severidade == "aviso" for _, severidade, _ in found)


def test_recommendations_follow_the_catalog_parameter():
    catch = "    BEGIN CATCH\n        ROLLBACK;\n    END CATCH\n"
    sql = _proc("    BEGIN TRY\n        BEGIN TRAN;\n        COMMIT;\n    END TRY\n" + catch, xact_abort=False)
    only_throw = _rule(parametros={"recomendacoes_aviso": ["THROW no CATCH"]})
    assert len(_findings(sql, only_throw)) == 1
    assert _findings(sql, _rule(parametros={"recomendacoes_aviso": []})) == []


def test_no_recommendation_for_a_procedure_without_a_transaction():
    assert _findings(_proc("    SELECT 1;\n", xact_abort=False)) == []


# --- Dynamic SQL ------------------------------------------------------------------------------

def test_begin_tran_in_dynamic_sql_is_a_warning_for_the_database_specialist():
    sql = _proc(
        "    EXEC('BEGIN TRAN; UPDATE dbo.T SET A = 1; COMMIT;');\n"
        "    EXEC sp_executesql N'BEGIN TRANSACTION; DELETE FROM dbo.T; COMMIT;';\n"
        "    DECLARE @sql NVARCHAR(MAX) = N'begin tran';\n"
        "    SET @sql = @sql + N'; update dbo.T set A = 2; commit';\n"
        "    EXEC(@sql);\n"
    )
    found = _findings(sql)
    assert found == [("sql_dinamico", "aviso", 5), ("sql_dinamico", "aviso", 6), ("sql_dinamico", "aviso", 7)]


def test_dynamic_sql_without_a_transaction_is_not_reported():
    assert _findings(_proc("    EXEC('UPDATE dbo.T SET A = 1');\n")) == []


# --- False positives --------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    "    -- BEGIN TRAN (comentado)\n    SELECT 1;\n",
    "    /* BEGIN TRANSACTION\n       UPDATE dbo.T SET A = 1 */\n    SELECT 1;\n",
    "    PRINT 'begin tran não é aberto aqui';\n",
    "    SELECT 'BEGIN TRAN' AS Mensagem;\n",
    "    DECLARE @BeginTran INT = 1;\n    SELECT @BeginTran;\n",
    "    BEGIN TRY\n        SELECT 1;\n    END TRY\n    BEGIN CATCH\n        SELECT ERROR_MESSAGE();\n    END CATCH\n",
    "    IF @@TRANCOUNT > 0 COMMIT;\n",
])
def test_no_false_positive_without_a_real_transaction(body):
    assert _findings(_proc(body)) == []


# --- Criterion 6: triggers and loose scripts are not evaluated --------------------------------

@pytest.mark.parametrize("sql", [
    "CREATE TRIGGER dbo.trg ON dbo.T AFTER INSERT AS\nBEGIN\n    BEGIN TRAN;\n    COMMIT;\nEND\n",
    "BEGIN TRAN;\nUPDATE dbo.T SET A = 1;\nCOMMIT;\n",
    "CREATE FUNCTION dbo.f() RETURNS INT AS\nBEGIN\n    RETURN 1;\nEND\nGO\nBEGIN TRANSACTION;\nCOMMIT;\n",
])
def test_triggers_functions_and_loose_scripts_are_not_evaluated(sql):
    assert _findings(sql) == []


def test_alter_and_create_or_alter_procedures_are_evaluated():
    for header in ("ALTER PROCEDURE", "CREATE OR ALTER PROCEDURE", "CREATE PROC"):
        sql = _proc("    BEGIN TRAN;\n    COMMIT;\n").replace("CREATE PROCEDURE", header)
        assert _findings(sql) == [("elemento_novo", "bloqueante", 5)], header


def test_only_the_violating_procedure_of_a_file_is_reported():
    sql = PADRAO + "GO\n" + _proc("    BEGIN TRAN;\n    COMMIT;\n", name="dbo.p2")
    contexto = analysis.analyze_snippet("db/varias.sql", sql)
    assert [(f.elemento, f.linha) for f in catalog.apply_rule(_rule(), contexto)] == [("dbo.p2", 24)]


# --- Situation and effect in a real diff (criterion 5: untouched legacy -> only debt) ---------

class _Repo:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.mkdir(parents=True, exist_ok=True)
        self.git("init", "-q", "-b", "main")

    def git(self, *args: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(self.path), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false", *args],
            check=True, capture_output=True,
        )
        return result.stdout.decode().strip()

    def commit(self, files: dict[str, str]) -> str:
        for name, content in files.items():
            target = self.path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8", newline="\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "c")
        return self.git("rev-parse", "HEAD")


LEGADO = _proc("    BEGIN TRAN;\n    UPDATE dbo.T SET A = 1;\n    COMMIT;\n", name="dbo.PR_LEGADO", xact_abort=False)
ALTERAVEL = _proc("    BEGIN TRAN;\n    UPDATE dbo.T SET B = 1;\n    COMMIT;\n", name="dbo.PR_ALTERAVEL")


def _pr_context(tmp_path: Path, base: dict, change: dict) -> AnalysisContext:
    repo = _Repo(tmp_path)
    base_sha = repo.commit(base)
    repo.git("checkout", "-q", "-b", "feature")
    head_sha = repo.commit(change)
    return analysis.analyze_diff(repo.path, base_sha, head_sha, context=30, ignored_patterns=IGNORED)


def _by_element(contexto: AnalysisContext, rule: Rule | None = None) -> dict[str, list[tuple[str, str]]]:
    found: dict[str, list[tuple[str, str]]] = {}
    for f in catalog.apply_rule(rule or _rule(), contexto):
        found.setdefault(f.elemento, []).append((f.situacao, f.severidade))
    return found


def test_each_situation_gets_the_catalog_effect(tmp_path):
    contexto = _pr_context(
        tmp_path,
        {"db/procs.sql": LEGADO + "GO\n" + ALTERAVEL},
        {
            # PR_LEGADO untouched (only a comment above it), PR_ALTERAVEL changed, PR_NOVA new.
            "db/procs.sql": "-- arquivo revisado\n" + LEGADO + "GO\n" + ALTERAVEL.replace("SET B = 1", "SET B = 2"),
            "db/nova.sql": _proc("    BEGIN TRAN;\n    COMMIT;\n", name="dbo.PR_NOVA"),
        },
    )
    assert _by_element(contexto) == {
        # Legacy left as it is: only debt, and no recommendation (it has no XACT_ABORT either).
        "dbo.PR_LEGADO": [("elemento_nao_tocado", "divida")],
        "dbo.PR_ALTERAVEL": [("elemento_alterado", "bloqueante")],
        "dbo.PR_NOVA": [("elemento_novo", "bloqueante")],
    }


def test_while_the_rule_is_in_aviso_status_nothing_blocks(tmp_path):
    contexto = analysis.analyze_snippet("db/p.sql", _proc("    BEGIN TRAN;\n    COMMIT;\n"))
    assert [f.severidade for f in catalog.apply_rule(_rule(status="aviso"), contexto)] == ["aviso"]


# --- Criterion 7: a suppression comment is ignored and the attempt shows ----------------------

def test_a_suppression_of_obr01_is_ignored_and_reported(tmp_path):
    sql = "-- difsec:ignore OBR-01 motivo: integração antiga\n" + _proc("    BEGIN TRAN;\n    COMMIT;\n")
    found = _findings(sql)
    assert ("elemento_novo", "bloqueante", 6) in found  # the rule still applies
    assert ("supressao_ignorada", "aviso", 1) in found
    contexto = analysis.analyze_snippet("db/p.sql", sql)
    (attempt,) = [f for f in catalog.apply_rule(_rule(), contexto) if f.situacao == "supressao_ignorada"]
    assert attempt.elemento == "dbo.p" and "integração antiga" in attempt.mensagem


def test_a_suppression_inside_the_procedure_is_also_reported():
    sql = _proc("    -- difsec:ignore OBR-01 motivo: x\n    BEGIN TRAN;\n    COMMIT;\n")
    assert sorted(s for s, _, _ in _findings(sql)) == ["elemento_novo", "supressao_ignorada"]


def test_a_suppression_kept_in_untouched_legacy_is_not_reported_again(tmp_path):
    legado = "-- difsec:ignore OBR-01 motivo: antigo\n" + LEGADO
    contexto = _pr_context(
        tmp_path, {"db/procs.sql": legado + "GO\n" + ALTERAVEL},
        {"db/procs.sql": legado + "GO\n" + ALTERAVEL.replace("SET B = 1", "SET B = 2")},
    )
    found = _by_element(contexto)
    assert found["dbo.PR_LEGADO"] == [("elemento_nao_tocado", "divida")]
    assert all(s != "supressao_ignorada" for items in found.values() for s, _ in items)


def test_a_suppression_of_another_rule_is_not_obr01s_business():
    sql = "-- difsec:ignore SQL-PROC-001 motivo: integração externa\n" + PADRAO
    assert _findings(sql) == []


# --- Recording: review findings and the legacy sweep ------------------------------------------

def _db(repo_path: Path | None = None):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    ).execution_options(schema_translate_map={"difsec": None})
    Base.metadata.create_all(engine)
    DifSecBase.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as s:
        repo = SqlRuleCatalogRepository(s)
        for chave, valor in seed.CONFIGURACAO_REVIEW.items():
            repo.set_config(chave, valor)
        for data in seed.RULES:
            rule = Rule.from_json(data)
            rule.versao, rule.atualizado_por = 1, seed.SEED_AUTHOR
            repo.write_rule(rule)
        s.commit()
    return factory


@pytest.fixture
def db(monkeypatch):
    factory = _db()

    class _Provider(SqlRepositoryProvider):
        def __enter__(self):
            self._session = factory()
            return self

    for module in (catalog, sweep):
        monkeypatch.setattr(module, "get_repository_provider", _Provider)
    # Whatever else a check reaches through get_repository_provider lands here too, never on
    # the real database.
    monkeypatch.setattr(repository_provider, "SessionLocal", factory)
    monkeypatch.setattr(catalog, "_cache", catalog._RulesCache())
    monkeypatch.setattr(catalog, "CHECKERS", {"OBR-01": ObrigatoriaTransacaoTryCatch()})
    return factory


def _review(factory, repo_path: Path, base_sha: str, head_sha: str) -> tuple[int, int]:
    with factory() as s:
        project = m.ProjectModel(slug="p", name="P", repository_path=str(repo_path))
        s.add(project)
        s.flush()
        demand = m.DemandModel(
            project_id=project.id, title="Revisão de código", description="", status="completed",
            base_commit=base_sha, analyzed_commit=head_sha,
        )
        s.add(demand)
        s.flush()
        review = ExecucaoReviewModel(pr_id=f"demanda-{demand.id}", commit_hash=head_sha, decisao="APROVADA", duracao_ms=1, demanda_id=demand.id)
        s.add(review)
        s.commit()
        return demand.id, review.execucao_id


def test_a_review_stores_each_finding_with_situation_severity_and_rule_version(tmp_path, db):
    repo = _Repo(tmp_path)
    base_sha = repo.commit({"db/procs.sql": LEGADO})
    repo.git("checkout", "-q", "-b", "feature")
    head_sha = repo.commit({
        "db/procs.sql": "-- revisado\n" + LEGADO,
        "db/nova.sql": "-- difsec:ignore OBR-01 motivo: teste\n" + _proc("    BEGIN TRAN;\n    COMMIT;\n", name="dbo.PR_NOVA"),
    })
    demand_id, execucao_id = _review(db, repo.path, base_sha, head_sha)

    catalog.check_review(demand_id)

    with db() as s:
        stored = SqlRuleCatalogRepository(s).list_findings(execucao_id)
        decisao = s.get(ExecucaoReviewModel, execucao_id).decisao
    assert sorted((f.elemento, f.situacao, f.severidade, f.regra_versao) for f in stored) == [
        ("dbo.PR_LEGADO", "elemento_nao_tocado", "divida", 1),
        ("dbo.PR_NOVA", "elemento_novo", "bloqueante", 1),
        ("dbo.PR_NOVA", "supressao_ignorada", "aviso", 1),
    ]
    # E6: the technical recommendation follows the findings (a bloqueante one) — never a decision.
    assert decisao == "REPROVADA"


def _legacy_repo(tmp_path: Path) -> _Repo:
    repo = _Repo(tmp_path)
    repo.commit({
        "BancoDeDados/PROCEDURES/PR_LEGADO.sql": LEGADO,
        "BancoDeDados/PROCEDURES/PR_OK.sql": PADRAO,
        "BancoDeDados/PROCEDURES/PR_SEM_TRAN.sql": _proc("    SELECT 1;\n", name="dbo.PR_SEM_TRAN"),
        "BancoDeDados/PROCEDURES/PR_CATCH.sql": _proc(
            "    BEGIN TRY\n        BEGIN TRAN;\n        COMMIT;\n    END TRY\n    BEGIN CATCH\n        PRINT 1;\n    END CATCH\n",
            name="dbo.PR_CATCH",
        ),
        "BancoDeDados/SCRIPTS/carga.sql": "BEGIN TRAN;\nUPDATE dbo.T SET A = 1;\nCOMMIT;\n",
        "BancoDeDados/TRIGGERS/trg.sql": "CREATE TRIGGER dbo.trg ON dbo.T AFTER INSERT AS\nBEGIN\n    BEGIN TRAN;\n    COMMIT;\nEND\n",
    })
    return repo


def test_the_legacy_sweep_records_debt_only_traceable_and_idempotent(tmp_path, db):
    repo = _legacy_repo(tmp_path / "repo")
    # A review's own finding, which the sweep must never touch.
    with db() as s:
        review = ExecucaoReviewModel(pr_id="PR-1", commit_hash="0" * 40, decisao="APROVADA", duracao_ms=1)
        s.add(review)
        s.flush()
        s.add(AchadoModel(
            execucao_id=review.execucao_id, pr_id="PR-1", regra_id="OBR-01", regra_versao=1, origem="regra",
            arquivo="x.sql", situacao="elemento_novo", severidade="bloqueante", mensagem="do review",
        ))
        s.commit()

    first = sweep.sweep_legacy(repo.path, "main")
    again = sweep.sweep_legacy(repo.path, "main")

    commit = repo.git("rev-parse", "HEAD")
    assert first.pr_id == again.pr_id == f"legado-{commit}" and len(first.pr_id) <= 50
    assert (first.removidos, again.removidos) == (0, 2)  # the re-run replaced its own two rows
    with db() as s:
        rows = s.execute(select(AchadoModel).order_by(AchadoModel.arquivo)).scalars().all()
    legacy = [r for r in rows if r.execucao_id is None]
    assert [(r.elemento, r.severidade, r.situacao, r.regra_id, r.regra_versao, r.pr_id) for r in legacy] == [
        ("dbo.PR_CATCH", "divida", "elemento_nao_tocado", "OBR-01", 1, f"legado-{commit}"),
        ("dbo.PR_LEGADO", "divida", "elemento_nao_tocado", "OBR-01", 1, f"legado-{commit}"),
    ]
    assert [(r.pr_id, r.mensagem) for r in rows if r.execucao_id is not None] == [("PR-1", "do review")]
    # Scripts and triggers aren't procedures: never swept.
    assert {r.procedure for r in first.procedures} == {"dbo.PR_LEGADO", "dbo.usp_Exemplo", "dbo.PR_SEM_TRAN", "dbo.PR_CATCH"}


def test_the_legacy_sweep_reports(tmp_path, db):
    repo = _legacy_repo(tmp_path / "repo")
    result = sweep.sweep_legacy(repo.path, "main", record=False)
    sweep.write_csv(result, tmp_path / "DIVIDA-OBR01.csv")
    sweep.write_markdown(result, tmp_path / "DIVIDA-OBR01.md", "DIVIDA-OBR01.csv")

    rows = list(csv.DictReader((tmp_path / "DIVIDA-OBR01.csv").open(encoding="utf-8-sig"), delimiter=";"))
    assert {r["procedure"]: (r["status"], r["achados"]) for r in rows} == {
        "dbo.PR_CATCH": ("violacao", "1"), "dbo.PR_LEGADO": ("violacao", "1"),
        "dbo.usp_Exemplo": ("ok", "0"), "dbo.PR_SEM_TRAN": ("sem_transacao", "0"),
    }
    assert {r["commit"] for r in rows} == {result.commit} and {r["regra_versao"] for r in rows} == {"1"}
    report = (tmp_path / "DIVIDA-OBR01.md").read_text(encoding="utf-8")
    assert result.commit in report and "versão 1" in report and "não gravado" in report
    assert not result.gravado
    with db() as s:
        assert s.execute(select(AchadoModel)).scalars().all() == []
