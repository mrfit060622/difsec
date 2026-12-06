"""PLANO-DIFSEC E5: OBR-02, "Compatibilidade com SQL Server 2016 SP1".

One test per acceptance criterion, plus: each forbidden item's wrong example (and whether the
parse or the list stops it), false positives (comments, strings, schema-qualified functions,
columns and aliases named like an item), the situation and effect of each finding, a broken list
item, the suppression attempt, the entry point for AI-generated SQL (E16) and the legacy sweep
over procedures and loose scripts.

Runs the real parsing sidecar; never touches the real database or the LegacyApp checkout.
"""

from __future__ import annotations

import copy
import csv
import re
import shutil
from pathlib import Path

import pytest
from sqlalchemy import select

from psycortex.application import diff_analysis_service as analysis
from psycortex.application import golden_set_service
from psycortex.application import legacy_sweep_service as sweep
from psycortex.application import rule_catalog_service as catalog
from psycortex.application.rules.obr01_transacao import ObrigatoriaTransacaoTryCatch
from psycortex.application.rules.obr02_compatibilidade import ObrigatoriaCompatibilidade2016
from psycortex.domain.rule_catalog import AnalysisContext, Rule
from psycortex.infrastructure.db import catalog_obr02_e5 as e5
from psycortex.infrastructure.db import catalog_seed_e2 as seed
from psycortex.infrastructure.db.difsec_models import AchadoModel, ExecucaoReviewModel
from psycortex.infrastructure.db.rule_catalog_repository import SqlRuleCatalogRepository
from psycortex.infrastructure.parsing import analyzer_sidecar
from psycortex.infrastructure.parsing.analyzer_sidecar import AnalyzerUnavailable, SourceFile, analyzer_path
from tests.difsec.test_difsec_e4_obr01 import IGNORED, _db, _Repo, _review

pytestmark = [
    pytest.mark.skipif(shutil.which("git") is None, reason="git não está no PATH"),
    pytest.mark.skipif(
        shutil.which("dotnet") is None or not analyzer_path().is_file(),
        reason="sidecar não compilado (dotnet publish -c Release -o sidecar/bin)",
    ),
]

SEED_OBR02 = next(r for r in seed.RULES if r["id"] == "OBR-02")
ROOT = Path(__file__).resolve().parents[2]


def _rule(**changes) -> Rule:
    """OBR-02 version 2, as published in E5."""
    rule = Rule.from_json(e5.obr02_version_2(copy.deepcopy(SEED_OBR02)))
    rule.versao = 2
    for key, value in changes.items():
        setattr(rule, key, value)
    return rule


def _findings(sql: str, rule: Rule | None = None, path: str = "db/p.sql") -> list[tuple[str, str, int]]:
    """(situação, severidade, linha) of every finding on `sql` as a brand-new file."""
    contexto = analysis.analyze_snippet(path, sql)
    return [(f.situacao, f.severidade, f.linha) for f in catalog.apply_rule(rule or _rule(), contexto)]


def _messages(sql: str, rule: Rule | None = None) -> list[str]:
    return [f.mensagem for f in catalog.apply_rule(rule or _rule(), analysis.analyze_snippet("db/p.sql", sql))]


def _parses(sql: str) -> bool:
    return not analyzer_sidecar.analyze([SourceFile("0", "sql", sql)])["0"]["erros"]


# --- Criterion 1: every forbidden item has a wrong example that rejects -----------------------

# What stops each item: the TSql130Parser itself, or only the itens_proibidos list.
BARRADO_PELO_PARSE = {
    "JSON_OBJECT", "IS [NOT] DISTINCT FROM", "WINDOW",
    "Tabela de grafo (AS NODE / AS EDGE)", "Rebuild de índice retomável (RESUMABLE = ON)",
}


def test_every_forbidden_item_has_exactly_one_wrong_example():
    assert set(e5.EXEMPLOS_ERRADOS) == {i["item"] for i in e5.ITENS_PROIBIDOS}
    errados = [e for e in _rule().exemplos if e.tipo == "errado"]
    assert len(errados) == len(e5.ITENS_PROIBIDOS)


@pytest.mark.parametrize("item", [i["item"] for i in e5.ITENS_PROIBIDOS])
def test_each_items_wrong_example_is_blocking_and_names_its_barrier(item):
    _, sql = e5.EXEMPLOS_ERRADOS[item]
    contexto = analysis.analyze_snippet("db/p.sql", sql)
    found = catalog.apply_rule(_rule(), contexto)
    assert found and {(f.situacao, f.severidade) for f in found} == {("elemento_novo", "bloqueante")}
    assert len(found) == 1, [f.mensagem for f in found]  # one finding per problem, not one per layer
    (finding,) = found
    if item in BARRADO_PELO_PARSE:
        assert not _parses(sql)
        assert "TSql130Parser" in finding.mensagem
    else:
        assert _parses(sql), "o parser aceita: quem barra é a lista itens_proibidos"
        assert "TSql130Parser" not in finding.mensagem
    # The message says which item, except for a parse error the list can't name (JSON_OBJECT's
    # "key: value" fails before any call exists) — it still names it as the probable cause.
    assert item in finding.mensagem


def test_the_published_version_validates_against_the_real_checker():
    result = catalog.validate_examples(_rule())
    assert result.verificado and result.aprovada, [(e.descricao, e.detalhe) for e in result.exemplos if not e.passou]


def test_the_seeded_version_1_still_validates():
    rule = Rule.from_json(copy.deepcopy(SEED_OBR02))
    rule.versao = 1
    result = catalog.validate_examples(rule)
    assert result.aprovada, [(e.descricao, e.detalhe) for e in result.exemplos if not e.passou]


# --- Criterion 2: STRING_AGG, TRIM or CONCAT_WS in a new or changed element -> rejected --------

@pytest.mark.parametrize("call", ["STRING_AGG(c.Nome, ',')", "TRIM(c.Nome)", "CONCAT_WS(',', c.Nome, c.Cidade)"])
def test_string_agg_trim_and_concat_ws_are_blocking_when_new_or_changed(tmp_path, call):
    base = "CREATE PROCEDURE dbo.PR_A\nAS\nBEGIN\n    SELECT c.Nome FROM dbo.Cliente AS c;\nEND\n"
    contexto = _pr_context(tmp_path, {"db/a.sql": base}, {
        "db/a.sql": base.replace("SELECT c.Nome", f"SELECT {call}"),
        "db/b.sql": f"CREATE VIEW dbo.V AS\nSELECT {call} AS X FROM dbo.Cliente AS c;\n",
    })
    assert _by_file(contexto) == {
        "db/a.sql": [("elemento_alterado", "bloqueante", 4)],
        "db/b.sql": [("elemento_novo", "bloqueante", 2)],
    }


# --- Criterion 3: CREATE OR ALTER is not rejected ---------------------------------------------

def test_create_or_alter_and_drop_if_exists_are_2016_sp1():
    sql = (
        "DROP PROCEDURE IF EXISTS dbo.PR_VELHA;\nGO\n"
        "CREATE OR ALTER PROCEDURE dbo.PR_NOVA\nAS\nBEGIN\n    SELECT 1;\nEND\nGO\n"
        "CREATE OR ALTER VIEW dbo.V AS SELECT 1 AS A;\nGO\n"
    )
    assert _findings(sql) == []


# --- Criterion 4: every convention item found in the code is in the list, with its origin -----

def _items() -> dict[str, dict]:
    return {i["item"]: i for i in _rule().parametros["itens_proibidos"]}


def test_every_item_has_its_origin_and_how_it_is_checked():
    for item in _rule().parametros["itens_proibidos"]:
        assert item["origem"].strip() and item["verificacao"] in ("funcao", "argumentos", "collation", "sintaxe")
        assert item["desde"] in ("2017", "2019", "2022")
        if item["verificacao"] == "sintaxe":
            re.compile(item["padrao"])


def test_the_lista_base_of_anexo_a_is_kept_whole():
    base_v1 = {i["item"] for i in SEED_OBR02["parametros"]["itens_proibidos"]}
    assert base_v1 <= set(_items())
    assert all("Lista-base" in _items()[nome]["origem"] for nome in base_v1)


def test_the_database_engineer_convention_is_in_the_list():
    persona = (ROOT / "projects/default/specialists/database-engineer.md").read_text(encoding="utf-8")
    items = _items()
    # The convention, term by term, and the item that covers it.
    covers = {
        "`STRING_AGG`": "STRING_AGG", "`TRIM` de um argumento só": "TRIM", "`CONCAT_WS`": "CONCAT_WS",
        "`TRANSLATE`": "TRANSLATE", "`NODE`/`EDGE`": "Tabela de grafo (AS NODE / AS EDGE)",
        "colações UTF-8": "_UTF8", "online retomável": "Rebuild de índice retomável (RESUMABLE = ON)",
    }
    for term, item in covers.items():
        assert term in persona, f"a convenção mudou: {term!r} não está mais em database-engineer.md"
        assert "database-engineer.md" in items[item]["origem"]


def test_the_golden_set_function_list_is_in_the_list():
    names = re.search(r"\(([A-Z_|]+)\)", golden_set_service._POST_2016_FUNCTION.pattern).group(1).split("|")
    items = _items()
    assert all(items[n]["verificacao"] == "funcao" for n in names)


# --- Criterion 5: a script compatible with 2016 SP1 -> approved, no findings ------------------

COMPATIVEL = """-- STRING_AGG não existe no 2016: usar FOR XML PATH. TRIM(x) também não.
/* GREATEST(a, b) e CONCAT_WS ficam para quando houver 2022 */
CREATE OR ALTER PROCEDURE dbo.PR_COMPATIVEL
    @Lista VARCHAR(MAX),
    @Json NVARCHAR(MAX)
AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @Mensagem VARCHAR(200) = 'use STRING_AGG(x) só no 2017; TRANSLATE(a, b, c) também';
    SELECT LTRIM(RTRIM(s.value)) AS Item FROM STRING_SPLIT(@Lista, ',') AS s;
    SELECT j.[key], JSON_VALUE(@Json, '$.nome') AS Nome FROM OPENJSON(@Json) AS j;
    SELECT dbo.TRIM(c.Nome) AS Nome, c.TRIM, c.Nome COLLATE Latin1_General_CI_AI AS SemAcento,
           COUNT(*) OVER (PARTITION BY c.Cidade) AS NODE
    FROM dbo.Cliente AS c;
    SELECT STUFF((SELECT ',' + c.Nome FROM dbo.Cliente AS c FOR XML PATH(''), TYPE).value('.', 'NVARCHAR(MAX)'), 1, 1, '') AS Nomes;
    SELECT CASE WHEN @Lista IS NULL OR @Lista <> '' THEN 1 END AS Distinto;
    EXEC sp_executesql N'SELECT STRING_AGG(Nome, '','') FROM dbo.Cliente';
END
GO
CREATE TABLE dbo.Pessoa (Id INT NOT NULL, Nome VARCHAR(100) COLLATE Latin1_General_CI_AS NULL, Criado DATETIME DEFAULT (GETDATE()));
GO
CREATE TRIGGER dbo.trg_Pessoa ON dbo.Pessoa AFTER INSERT AS
BEGIN
    SELECT COUNT(*) AS NODE FROM inserted;
END
GO
ALTER INDEX IX_Pessoa ON dbo.Pessoa REBUILD WITH (ONLINE = ON);
"""


def test_a_2016_sp1_script_has_no_findings():
    assert _parses(COMPATIVEL)
    assert _findings(COMPATIVEL) == []


@pytest.mark.parametrize("sql", [
    "SELECT dbo.TRIM(@a) AS A;",                    # the database's own function, schema-qualified
    "SELECT t.TRIM, t.STRING_AGG FROM dbo.T AS t;",  # columns named like a function
    "SELECT LTRIM(@a) AS A, RTRIM(@a) AS B;",        # one argument: 2016
    "SELECT value FROM STRING_SPLIT(@a, ',');",     # two arguments: 2016
    "-- SELECT STRING_AGG(a, ',')\nSELECT 1;",       # in a comment
    "SELECT 'TRIM(a) e IS DISTINCT FROM' AS Texto;",  # in a string
    "SELECT COUNT(*) AS NODE FROM dbo.T;",           # an alias, not a graph table
    "SELECT 1 AS A -- WINDOW w AS (PARTITION BY a)\n;",
])
def test_no_false_positive(sql):
    assert _findings(sql) == []


# --- Criterion 6: an item added through the screen applies in the next review -----------------

@pytest.fixture
def db(monkeypatch):
    factory = _db()

    from psycortex.infrastructure.db.repository_provider import SqlRepositoryProvider

    class _Provider(SqlRepositoryProvider):
        def __enter__(self):
            self._session = factory()
            return self

    for module in (catalog, sweep):
        monkeypatch.setattr(module, "get_repository_provider", _Provider)
    monkeypatch.setattr(catalog, "_cache", catalog._RulesCache())
    monkeypatch.setattr(catalog, "CHECKERS", {"OBR-01": ObrigatoriaTransacaoTryCatch(), "OBR-02": ObrigatoriaCompatibilidade2016()})
    return factory


def _publish_v2() -> Rule:
    current = catalog.get_rule("OBR-02").to_json()
    outcome = catalog.save_rule(Rule.from_json(e5.obr02_version_2(current)), e5.PUBLISHED_BY, e5.MOTIVO)
    assert outcome.publicada, [(e.descricao, e.detalhe) for e in outcome.validacao.exemplos if not e.passou]
    return outcome.rule


def test_publishing_version_2_goes_through_the_audited_path(db):
    rule = _publish_v2()
    assert (rule.versao, rule.status, rule.atualizado_por) == (2, "ativa", "dev9")
    history = catalog.get_history("OBR-02")
    assert [(h.versao, h.alterado_por) for h in history][:2] == [(2, "dev9"), (1, seed.SEED_AUTHOR)]
    assert history[0].motivo == e5.MOTIVO
    # Importing the same content again changes nothing.
    assert catalog.save_rule(Rule.from_json(e5.obr02_version_2(rule.to_json())), "dev9", "de novo").alterada is False


def test_an_item_added_through_the_screen_applies_in_the_next_review(db):
    _publish_v2()
    sql = "CREATE PROCEDURE dbo.PR_X\nAS\nBEGIN\n    SELECT FORMAT(GETDATE(), 'yyyy') AS Ano;\nEND\n"
    contexto = analysis.analyze_snippet("db/x.sql", sql)
    assert [f for f in catalog.check(contexto) if f.regra_id == "OBR-02"] == []

    # The screen sends the whole rule with the edited parameter (RulesPage.tsx); no deploy.
    edited = catalog.get_rule("OBR-02")
    edited.parametros["itens_proibidos"] = edited.parametros["itens_proibidos"] + [
        {"item": "FORMAT", "desde": "2012", "verificacao": "funcao", "origem": "Tela (teste)"},
    ]
    outcome = catalog.save_rule(edited, "dev5", "teste: item novo pela tela")
    assert outcome.publicada and outcome.rule.versao == 3

    found = [f for f in catalog.check(contexto) if f.regra_id == "OBR-02"]
    assert [(f.regra_versao, f.situacao, f.severidade, f.linha) for f in found] == [(3, "elemento_novo", "bloqueante", 4)]
    assert "FORMAT" in found[0].mensagem


def test_a_broken_list_item_cannot_be_published(db):
    _publish_v2()
    edited = catalog.get_rule("OBR-02")
    edited.parametros["itens_proibidos"] = edited.parametros["itens_proibidos"] + [
        {"item": "X", "verificacao": "sintaxe", "padrao": "(sem fechar", "origem": "Tela"},
    ]
    outcome = catalog.save_rule(edited, "dev9", "padrão inválido")
    assert outcome.rule.status == "rascunho" and not outcome.publicada
    # The review keeps applying version 2.
    assert {r.regra_id: r.versao for r in catalog.rules_in_force()}["OBR-02"] == 2


def test_a_broken_list_item_is_only_a_warning():
    rule = _rule()
    rule.parametros["itens_proibidos"] = rule.parametros["itens_proibidos"] + [{"item": "LTRIM", "verificacao": "argumentos"}]
    found = catalog.apply_rule(rule, analysis.analyze_snippet("db/p.sql", "SELECT 1;"))
    assert [(f.situacao, f.severidade) for f in found] == [("configuracao_invalida", "aviso")]
    assert "max_argumentos" in found[0].mensagem


# --- Criterion 7 and the situation of each finding --------------------------------------------

def _pr_context(tmp_path: Path, base: dict, change: dict) -> AnalysisContext:
    repo = _Repo(tmp_path)
    base_sha = repo.commit(base)
    repo.git("checkout", "-q", "-b", "feature")
    head_sha = repo.commit(change)
    return analysis.analyze_diff(repo.path, base_sha, head_sha, context=30, ignored_patterns=IGNORED)


def _by_file(contexto: AnalysisContext, rule: Rule | None = None) -> dict[str, list[tuple[str, str, int]]]:
    found: dict[str, list[tuple[str, str, int]]] = {}
    for f in catalog.apply_rule(rule or _rule(), contexto):
        found.setdefault(f.arquivo, []).append((f.situacao, f.severidade, f.linha))
    return found


LEGADO = "CREATE PROCEDURE dbo.PR_LEGADO\nAS\nBEGIN\n    SELECT STRING_AGG(Nome, ',') FROM dbo.Cliente;\nEND\n"
OUTRA = "CREATE PROCEDURE dbo.PR_OUTRA\nAS\nBEGIN\n    SELECT 1 AS A;\nEND\n"


def test_untouched_legacy_is_only_debt(tmp_path):
    script = "UPDATE dbo.T SET Nome = TRIM(Nome);\n"
    contexto = _pr_context(
        tmp_path,
        {"db/procs.sql": LEGADO + "GO\n" + OUTRA, "db/carga.sql": script},
        {
            # PR_LEGADO untouched (PR_OUTRA changes); the script keeps its old line and gains one.
            "db/procs.sql": LEGADO + "GO\n" + OUTRA.replace("SELECT 1", "SELECT CONCAT_WS(',', 'a', 'b')"),
            "db/carga.sql": script + "UPDATE dbo.T SET Codigo = LTRIM(Codigo, '0');\n",
        },
    )
    found = {(f.arquivo, f.elemento, f.linha): (f.situacao, f.severidade) for f in catalog.apply_rule(_rule(), contexto)}
    assert found == {
        ("db/procs.sql", "dbo.PR_LEGADO", 4): ("elemento_nao_tocado", "divida"),
        ("db/procs.sql", "dbo.PR_OUTRA", 10): ("elemento_alterado", "bloqueante"),
        ("db/carga.sql", None, 1): ("elemento_nao_tocado", "divida"),
        ("db/carga.sql", None, 2): ("elemento_alterado", "bloqueante"),
    }


def test_a_parse_error_rejects_with_line_and_column(tmp_path):
    contexto = _pr_context(tmp_path, {"db/a.sql": OUTRA}, {"db/a.sql": OUTRA + "GO\nSELECT * FROM WHERE;\n"})
    (finding,) = catalog.apply_rule(_rule(), contexto)
    assert (finding.situacao, finding.severidade, finding.linha) == ("elemento_alterado", "bloqueante", 7)
    assert "linha 7, coluna" in finding.mensagem and "TSql130Parser" in finding.mensagem


def test_an_old_parse_error_the_pr_does_not_touch_is_debt(tmp_path):
    quebrado = "SELECT * FROM WHERE;\n"
    contexto = _pr_context(tmp_path, {"db/u.sql": quebrado}, {"db/u.sql": quebrado + "SELECT 1;\n"})
    assert _by_file(contexto) == {"db/u.sql": [("elemento_nao_tocado", "divida", 1)]}


def test_while_the_rule_is_in_aviso_status_nothing_blocks():
    assert {s for _, s, _ in _findings("SELECT TRIM(@a);", _rule(status="aviso"))} == {"aviso"}


def test_a_suppression_of_obr02_is_ignored_and_reported():
    sql = "-- difsec:ignore OBR-02 motivo: o banco do cliente é 2019\nSELECT TRIM(@a) AS A;\n"
    assert sorted(_findings(sql)) == [("elemento_novo", "bloqueante", 2), ("supressao_ignorada", "aviso", 1)]


def test_every_occurrence_is_reported_once_with_its_line():
    sql = "SELECT TRIM(@a), TRIM(@b),\n       STRING_AGG(x, ',')\nFROM dbo.T;\n"
    messages = _messages(sql)
    assert len(messages) == 3 and sum("TRIM" in m for m in messages) == 2


# --- Task 8: SQL generated by the AI (E16) ----------------------------------------------------

def test_generated_sql_goes_through_obr01_and_obr02(db):
    _publish_v2()
    sql = "CREATE PROCEDURE dbo.PR_IA\nAS\nBEGIN\n    BEGIN TRAN;\n    UPDATE dbo.T SET A = TRIM(A);\n    COMMIT;\nEND\n"
    found = catalog.check_generated_sql(sql)
    blocking = {f.regra_id for f in found if f.severidade == "bloqueante"}
    assert blocking == {"OBR-01", "OBR-02"}  # plus OBR-01's XACT_ABORT recommendation, an aviso
    assert catalog.check_generated_sql(seed.RULES[0]["exemplos"][0]["conteudo"]) == []


def test_generated_sql_fails_closed_without_the_sidecar(db, monkeypatch):
    def unavailable(files):
        raise AnalyzerUnavailable("sem dotnet")

    monkeypatch.setattr(analyzer_sidecar, "analyze", unavailable)
    with pytest.raises(catalog.SqlNotChecked):
        catalog.check_generated_sql("SELECT TRIM(@a);")


# --- Task 9: the legacy sweep, procedures and loose scripts -----------------------------------

def _legacy_repo(tmp_path: Path) -> _Repo:
    repo = _Repo(tmp_path)
    repo.commit({
        "BancoDeDados/PROCEDURES/PR_LEGADO.sql": LEGADO,
        "BancoDeDados/PROCEDURES/PR_OUTRA.sql": OUTRA,
        "BancoDeDados/TABELAS/Mensagem.sql": e5.EXEMPLOS_ERRADOS["_UTF8"][1],
        "BancoDeDados/UTEIS/quebrado.sql": "SELECT * FROM WHERE;\n",
        "BancoDeDados/SCRIPTS/ok.sql": "UPDATE dbo.T SET A = LTRIM(RTRIM(A));\n",
    })
    return repo


def test_the_legacy_sweep_records_debt_for_procedures_and_scripts(tmp_path, db):
    _publish_v2()
    repo = _legacy_repo(tmp_path / "repo")
    with db() as s:
        review = ExecucaoReviewModel(pr_id="PR-1", commit_hash="0" * 40, decisao="APROVADA", duracao_ms=1)
        s.add(review)
        s.flush()
        s.add(AchadoModel(
            execucao_id=review.execucao_id, pr_id="PR-1", regra_id="OBR-02", regra_versao=2, origem="regra",
            arquivo="x.sql", situacao="elemento_novo", severidade="bloqueante", mensagem="do review",
        ))
        s.commit()

    first = sweep.sweep_legacy(repo.path, "main", regra_id="OBR-02")
    again = sweep.sweep_legacy(repo.path, "main", regra_id="OBR-02")

    commit = repo.git("rev-parse", "HEAD")
    assert not first.por_procedure and first.arquivos == 5
    assert (first.removidos, again.removidos) == (0, 3)
    with db() as s:
        rows = s.execute(select(AchadoModel).order_by(AchadoModel.arquivo)).scalars().all()
    legacy = [(r.arquivo, r.linha, r.severidade, r.situacao, r.regra_versao, r.pr_id) for r in rows if r.execucao_id is None]
    assert legacy == [
        ("BancoDeDados/PROCEDURES/PR_LEGADO.sql", 4, "divida", "elemento_nao_tocado", 2, f"legado-{commit}"),
        ("BancoDeDados/TABELAS/Mensagem.sql", 3, "divida", "elemento_nao_tocado", 2, f"legado-{commit}"),
        ("BancoDeDados/UTEIS/quebrado.sql", 1, "divida", "elemento_nao_tocado", 2, f"legado-{commit}"),
    ]
    assert [(r.pr_id, r.mensagem) for r in rows if r.execucao_id is not None] == [("PR-1", "do review")]


def test_the_obr02_sweep_reports_per_file(tmp_path, db):
    _publish_v2()
    repo = _legacy_repo(tmp_path / "repo")
    result = sweep.sweep_legacy(repo.path, "main", regra_id="OBR-02", record=False)
    sweep.write_csv(result, tmp_path / "DIVIDA-OBR02.csv")
    sweep.write_markdown(result, tmp_path / "DIVIDA-OBR02.md", "DIVIDA-OBR02.csv")

    rows = list(csv.DictReader((tmp_path / "DIVIDA-OBR02.csv").open(encoding="utf-8-sig"), delimiter=";"))
    assert {Path(r["arquivo"]).name: (r["status"], r["achados"], r["linhas"]) for r in rows} == {
        "PR_LEGADO.sql": ("violacao", "1", "4"), "PR_OUTRA.sql": ("ok", "0", ""),
        "Mensagem.sql": ("violacao", "1", "3"), "quebrado.sql": ("violacao", "1", "1"), "ok.sql": ("ok", "0", ""),
    }
    assert {r["regra_versao"] for r in rows} == {"2"} and {r["commit"] for r in rows} == {result.commit}
    report = (tmp_path / "DIVIDA-OBR02.md").read_text(encoding="utf-8")
    assert result.commit in report and "versão 2" in report and "não gravado" in report and "STRING_AGG" in report
    with db() as s:
        assert s.execute(select(AchadoModel)).scalars().all() == []


def test_a_review_stores_obr02_findings_with_the_rule_version(tmp_path, db):
    _publish_v2()
    repo = _Repo(tmp_path)
    base_sha = repo.commit({"db/procs.sql": LEGADO})
    repo.git("checkout", "-q", "-b", "feature")
    head_sha = repo.commit({"db/procs.sql": "-- revisado\n" + LEGADO, "db/v.sql": "CREATE VIEW dbo.V AS SELECT TRIM(' a ') AS A;\n"})
    demand_id, execucao_id = _review(db, repo.path, base_sha, head_sha)

    catalog.check_review(demand_id)

    with db() as s:
        stored = SqlRuleCatalogRepository(s).list_findings(execucao_id)
        decisao = s.get(ExecucaoReviewModel, execucao_id).decisao
    assert sorted((f.arquivo, f.situacao, f.severidade, f.regra_versao) for f in stored if f.regra_id == "OBR-02") == [
        ("db/procs.sql", "elemento_nao_tocado", "divida", 2),
        ("db/v.sql", "elemento_novo", "bloqueante", 2),
    ]
    assert decisao == "REPROVADA"  # E6: the technical recommendation, never a decision
