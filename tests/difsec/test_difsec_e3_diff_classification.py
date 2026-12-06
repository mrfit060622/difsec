"""PLANO-DIFSEC E3: reading the diff and classifying elements — one test per acceptance criterion,
plus renames, moved procedures, UTF-16 scripts and line mapping.

Runs the real parsing sidecar (sidecar/bin/DifSec.Analyzer.dll, ScriptDom + Roslyn) against a
throwaway git repository: base commit on `main`, the PR on `feature`, compared from the merge-base
exactly like a review. Never touches the real database or the LegacyApp checkout.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from psycortex.application import diff_analysis_service as analysis
from psycortex.application import review_material_service
from psycortex.application import rule_catalog_service as catalog
from psycortex.domain.diff_context import is_ignored, parse_hunks
from psycortex.domain.entities import Demand, Project
from psycortex.domain.rule_catalog import AnalysisContext, Rule, RuleFinding
from psycortex.infrastructure.db import catalog_seed_e2 as seed
from psycortex.infrastructure.db import models as m
from psycortex.infrastructure.db.base import Base
from psycortex.infrastructure.db.difsec_models import DifSecBase, ExecucaoReviewModel
from psycortex.infrastructure.db.repository_provider import SqlRepositoryProvider
from psycortex.infrastructure.db.rule_catalog_repository import SqlRuleCatalogRepository
from psycortex.infrastructure.parsing.analyzer_sidecar import analyzer_path
from psycortex.infrastructure.vcs.git_diff_reader import read_branch_diff

pytestmark = [
    pytest.mark.skipif(shutil.which("git") is None, reason="git não está no PATH"),
    pytest.mark.skipif(
        shutil.which("dotnet") is None or not analyzer_path().is_file(),
        reason="sidecar não compilado (dotnet publish -c Release -o sidecar/bin)",
    ),
]

IGNORED = ["*.Designer.cs", "*.resx", "bin/", "obj/", "packages/", "*.lock", "*.dll", "*.exe", "*.pdb"]

P_TARGET = """-- Procedure de consulta
CREATE PROCEDURE dbo.PR_CONSULTA
    @ID INT
AS
BEGIN
    SELECT NOME FROM dbo.CLIENTE WHERE ID = @ID
END
GO
"""


class _Repo:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.git("init", "-q", "-b", "main")

    def git(self, *args: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(self.path), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false", *args],
            check=True, capture_output=True,
        )
        return result.stdout.decode().strip()

    def write(self, files: dict[str, str | bytes | None]) -> None:
        for name, content in files.items():
            target = self.path / name
            if content is None:
                target.unlink()
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                target.write_bytes(content)
            else:
                target.write_text(content, encoding="utf-8", newline="\n")

    def commit(self, files: dict[str, str | bytes | None], message: str = "c") -> str:
        self.write(files)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")


def _pr(tmp_path: Path, base: dict, change: dict, ignored=IGNORED) -> AnalysisContext:
    repo = _Repo(tmp_path)
    base_sha = repo.commit(base or {"README.md": "x\n"})
    repo.git("checkout", "-q", "-b", "feature")
    head_sha = repo.commit(change)
    return analysis.analyze_diff(repo.path, base_sha, head_sha, context=30, ignored_patterns=ignored)


def _situations(contexto: AnalysisContext) -> dict[str, str]:
    return {e.nome: e.situacao for e in contexto.elementos()}


# --- Criterion 1: only comments or whitespace changed -> elemento_nao_tocado ----------------

def test_a_procedure_with_only_comments_and_whitespace_changed_is_untouched(tmp_path):
    cosmetic = """/* cabeçalho novo
   com várias linhas */
create   procedure [dbo].[PR_CONSULTA]
    @ID int
as
begin
    -- comentário dentro do corpo
    select NOME
      from dbo.CLIENTE
     where ID = @ID;
end
GO
"""
    contexto = _pr(tmp_path, {"db/PR_CONSULTA.sql": P_TARGET}, {"db/PR_CONSULTA.sql": cosmetic})

    assert _situations(contexto) == {"dbo.PR_CONSULTA": "elemento_nao_tocado"}
    sql = contexto.arquivo("db/PR_CONSULTA.sql")
    assert sql.situacao == "elemento_nao_tocado" and sql.hunks  # the text did change


# --- Criterion 2: one statement changed -> elemento_alterado ----------------------------------

def test_a_procedure_with_one_statement_changed_is_changed(tmp_path):
    changed = P_TARGET.replace("SELECT NOME FROM", "SELECT NOME, CPF FROM")
    contexto = _pr(tmp_path, {"db/PR_CONSULTA.sql": P_TARGET}, {"db/PR_CONSULTA.sql": changed})

    (element,) = contexto.elementos()
    assert (element.nome, element.situacao) == ("dbo.PR_CONSULTA", "elemento_alterado")
    assert element.linhas_alteradas == [6]  # task 7: the message points at the right line


# --- Criterion 3: absent from the target -> elemento_novo -------------------------------------

def test_a_procedure_absent_from_the_target_is_new(tmp_path):
    new_proc = "CREATE PROCEDURE dbo.PR_NOVA AS SELECT 1\nGO\n"
    contexto = _pr(tmp_path, {"db/PR_CONSULTA.sql": P_TARGET}, {"db/PR_NOVA.sql": new_proc})

    assert _situations(contexto) == {"dbo.PR_NOVA": "elemento_novo"}
    assert contexto.arquivo("db/PR_NOVA.sql").status == "A"


def test_a_renamed_procedure_is_new(tmp_path):
    # Task 5: old name removed, new name created (same file, same body) -> elemento_novo.
    renamed = P_TARGET.replace("dbo.PR_CONSULTA", "dbo.PR_CONSULTA_CLIENTE")
    contexto = _pr(tmp_path, {"db/PR_CONSULTA.sql": P_TARGET}, {"db/PR_CONSULTA.sql": renamed})

    assert _situations(contexto) == {"dbo.PR_CONSULTA_CLIENTE": "elemento_novo"}


def test_a_procedure_only_moved_to_another_file_keeps_its_classification(tmp_path):
    contexto = _pr(
        tmp_path,
        {"db/antigo/PR_CONSULTA.sql": P_TARGET},
        {"db/antigo/PR_CONSULTA.sql": None, "db/novo/consultas.sql": "-- movida\n" + P_TARGET},
    )

    (element,) = contexto.elementos()
    assert element.situacao == "elemento_nao_tocado"
    assert element.arquivo_destino == "db/antigo/PR_CONSULTA.sql"
    assert contexto.arquivo("db/novo/consultas.sql").status == "R"


def test_a_procedure_found_elsewhere_in_the_target_is_not_new(tmp_path):
    # Too different from any old file for git to call it a rename: found by searching the target.
    others = "".join(f"CREATE PROCEDURE dbo.PR_EXTRA_{i} AS SELECT {i}\nGO\n" for i in range(30))
    contexto = _pr(
        tmp_path,
        {"db/antigo/PR_CONSULTA.sql": P_TARGET},
        {"db/novo/consultas.sql": others + P_TARGET.replace("SELECT NOME FROM", "SELECT NOME, CPF FROM")},
    )

    by_name = {e.nome: e for e in contexto.elementos()}
    assert contexto.arquivo("db/novo/consultas.sql").status == "A"
    assert (by_name["dbo.PR_CONSULTA"].situacao, by_name["dbo.PR_CONSULTA"].arquivo_destino) == (
        "elemento_alterado", "db/antigo/PR_CONSULTA.sql",
    )
    assert by_name["dbo.PR_EXTRA_0"].situacao == "elemento_novo"


# --- Criterion 4: several procedures in one file, each classified on its own ------------------

def test_each_procedure_of_a_file_is_classified_separately(tmp_path):
    target = P_TARGET + "CREATE PROCEDURE dbo.PR_B AS\n    UPDATE dbo.T SET A = 1\nGO\n"
    pr = (
        P_TARGET.replace("-- Procedure de consulta", "-- só o comentário mudou")
        + "CREATE PROCEDURE dbo.PR_B AS\n    UPDATE dbo.T SET A = 2\nGO\n"
        + "CREATE PROCEDURE dbo.PR_C AS\n    DELETE FROM dbo.T\nGO\n"
    )
    contexto = _pr(tmp_path, {"db/varias.sql": target}, {"db/varias.sql": pr})

    assert _situations(contexto) == {
        "dbo.PR_CONSULTA": "elemento_nao_tocado",
        "dbo.PR_B": "elemento_alterado",
        "dbo.PR_C": "elemento_novo",
    }
    sql = contexto.arquivo("db/varias.sql")
    # Task 7: every added line maps to the procedure that contains it.
    added = {line.linha_nova: line.elemento for h in sql.hunks for line in h.linhas if line.tipo == "+"}
    assert added[10] == "dbo.PR_B" and added[13] == "dbo.PR_C"
    assert sql.elemento_na_linha(13).nome == "dbo.PR_C"


# --- Criterion 5: CREATE OR ALTER PROCEDURE is recognized and classified ----------------------

def test_create_or_alter_is_recognized_and_classified(tmp_path):
    same_body = P_TARGET.replace("CREATE PROCEDURE", "CREATE OR ALTER PROCEDURE")
    other = "CREATE OR ALTER PROC dbo.PR_OUTRA AS SELECT 2\nGO\n"
    contexto = _pr(
        tmp_path,
        {"db/PR_CONSULTA.sql": P_TARGET},
        {"db/PR_CONSULTA.sql": same_body, "db/PR_OUTRA.sql": other},
    )

    by_name = {e.nome: e for e in contexto.elementos()}
    assert by_name["dbo.PR_CONSULTA"].declaracao == "create_or_alter"
    # CREATE -> CREATE OR ALTER with the same body is deployment, not a change of content.
    assert by_name["dbo.PR_CONSULTA"].situacao == "elemento_nao_tocado"
    assert (by_name["dbo.PR_OUTRA"].declaracao, by_name["dbo.PR_OUTRA"].situacao) == ("create_or_alter", "elemento_novo")


def test_alter_procedure_with_a_changed_body_is_changed(tmp_path):
    altered = P_TARGET.replace("CREATE PROCEDURE", "ALTER PROCEDURE").replace("WHERE ID = @ID", "WHERE ID = @ID AND ATIVO = 1")
    contexto = _pr(tmp_path, {"db/PR_CONSULTA.sql": P_TARGET}, {"db/PR_CONSULTA.sql": altered})

    (element,) = contexto.elementos()
    assert (element.declaracao, element.situacao) == ("alter", "elemento_alterado")


def test_a_utf16_script_is_read_and_classified(tmp_path):
    # SSMS saves scripts as UTF-16 LE with a BOM; git diffs them as binary.
    def utf16(text: str) -> bytes:
        return b"\xff\xfe" + text.replace("\n", "\r\n").encode("utf-16-le")

    changed = P_TARGET.replace("SELECT NOME FROM", "SELECT NOME, CPF FROM")
    contexto = _pr(tmp_path, {"db/PR_CONSULTA.sql": utf16(P_TARGET)}, {"db/PR_CONSULTA.sql": utf16(changed)})

    (element,) = contexto.elementos()
    assert element.situacao == "elemento_alterado" and element.linhas_alteradas == [6]


# --- Criterion 6: a C#/VB invocation outside the diff is not a chamada_nova -------------------

def test_csharp_invocations_outside_the_diff_are_not_new_calls(tmp_path):
    target = """class Servico
{
    void Gravar()
    {
        Validar(1);
        Log("início");
    }
}
"""
    pr = target.replace('        Log("início");\n', '        Log("início");\n        Executar("PR_CONSULTA", 2);\n')
    contexto = _pr(tmp_path, {"src/Servico.cs": target}, {"src/Servico.cs": pr})

    calls = contexto.arquivo("src/Servico.cs").chamadas_novas
    assert [(c.nome, c.linha, c.elemento, c.situacao) for c in calls] == [("Executar", 7, "Servico.Gravar", "chamada_nova")]
    assert calls[0].argumentos == ['"PR_CONSULTA"', "2"]
    assert _situations(contexto) == {"Servico.Gravar": "elemento_alterado"}


def test_vb_invocations_outside_the_diff_are_not_new_calls(tmp_path):
    target = """Public Class Tela
    Sub Carregar()
        Preencher(1)
    End Sub

    Sub Limpar()
        Zerar()
    End Sub
End Class
"""
    pr = target.replace("        Preencher(1)\n", "        Preencher(1)\n        Call Atualizar(2)\n").replace(
        "End Class\n", "\n    Function Nova() As Integer\n        Return Calcular(3)\n    End Function\nEnd Class\n",
    )
    contexto = _pr(tmp_path, {"web/Tela.vb": target}, {"web/Tela.vb": pr})

    calls = contexto.arquivo("web/Tela.vb").chamadas_novas
    assert [(c.nome, c.elemento) for c in calls] == [("Atualizar", "Tela.Carregar"), ("Calcular", "Tela.Nova")]
    assert _situations(contexto) == {
        "Tela.Carregar": "elemento_alterado", "Tela.Limpar": "elemento_nao_tocado", "Tela.Nova": "elemento_novo",
    }


# --- Criterion 7: ignored files reach no rule and no AI ---------------------------------------

def test_ignored_file_patterns():
    assert is_ignored("Web/Form1.Designer.cs", IGNORED)
    assert is_ignored("Web/Recursos.RESX", IGNORED)
    assert is_ignored("DLL/Com_APP/bin/Release/Com_APP.dll", IGNORED)
    assert is_ignored("src/obj/x.cs", IGNORED)
    assert not is_ignored("src/Form1.cs", IGNORED)
    assert not is_ignored("src/binario.cs", IGNORED)  # "bin/" is a folder, not a prefix
    assert is_ignored("WEB/Gerado/a.cs", ["web/gerado/"])


def _review_db(repo_path: Path, base_sha: str, head_sha: str):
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
        project = m.ProjectModel(slug="p", name="P", repository_path=str(repo_path))
        s.add(project)
        s.flush()
        demand = m.DemandModel(
            project_id=project.id, title="Revisão de código", description="", status="completed",
            base_commit=base_sha, analyzed_commit=head_sha,
        )
        s.add(demand)
        s.flush()
        s.add(ExecucaoReviewModel(pr_id=f"demanda-{demand.id}", commit_hash=head_sha, decisao="APROVADA", duracao_ms=1, demanda_id=demand.id))
        s.commit()
        demand_id = demand.id
    return factory, demand_id


class _SeenFiles:
    """Records every file a rule is shown, and reports one finding per file."""

    regra_id = "OBR-01"

    def __init__(self) -> None:
        self.vistos: list[str] = []

    def verificar(self, contexto: AnalysisContext, config: Rule) -> list[RuleFinding]:
        self.vistos += [a.caminho for a in contexto.arquivos]
        return [
            RuleFinding(arquivo=e.arquivo, mensagem="visto", situacao=e.situacao, linha=e.linha_inicio, elemento=e.nome)
            for e in contexto.elementos()
        ]


def test_ignored_files_reach_no_rule(tmp_path, monkeypatch):
    repo = _Repo(tmp_path)
    base_sha = repo.commit({"src/Form1.cs": "class Form1 { void A() { } }\n"})
    repo.git("checkout", "-q", "-b", "feature")
    head_sha = repo.commit({
        "src/Form1.cs": "class Form1 { void A() { B(); } }\n",
        "src/Form1.Designer.cs": "partial class Form1 { void InitializeComponent() { Gerado(); } }\n",
        "src/bin/Debug/app.config": "<x/>\n",
        "db/PR_NOVA.sql": "CREATE PROCEDURE dbo.PR_NOVA AS SELECT 1\n",
    })
    factory, demand_id = _review_db(repo.path, base_sha, head_sha)

    class _Provider(SqlRepositoryProvider):
        def __enter__(self):
            self._session = factory()
            return self

    monkeypatch.setattr(catalog, "get_repository_provider", _Provider)
    monkeypatch.setattr(catalog, "_cache", catalog._RulesCache())
    checker = _SeenFiles()
    monkeypatch.setattr(catalog, "CHECKERS", {"OBR-01": checker})

    findings = catalog.check_review(demand_id)

    assert sorted(checker.vistos) == ["db/PR_NOVA.sql", "src/Form1.cs"]
    assert {(f.arquivo, f.elemento, f.situacao) for f in findings} == {
        ("db/PR_NOVA.sql", "dbo.PR_NOVA", "elemento_novo"),
        ("src/Form1.cs", "Form1.A", "elemento_alterado"),
    }


def test_ignored_files_reach_no_ai(tmp_path, monkeypatch):
    repo = _Repo(tmp_path)
    repo.commit({"src/Form1.cs": "class Form1 { }\n"})
    repo.git("checkout", "-q", "-b", "feature")
    head_sha = repo.commit({
        "src/Form1.cs": "class Form1 { int ValorNovo = 1; }\n",
        "src/Form1.Designer.cs": "partial class Form1 { int SEGREDO_DO_DESIGNER = 2; }\n",
        "src/Form1.resx": "<root>RESX_GERADO</root>\n",
    })

    # The diff every reviewer reads (the demand's description).
    diff = read_branch_diff(repo.path, "main", "feature", ignored_patterns=IGNORED)
    assert "ValorNovo" in diff.diff_text
    assert "SEGREDO_DO_DESIGNER" not in diff.diff_text and "RESX_GERADO" not in diff.diff_text
    assert sorted(diff.ignored_files) == ["src/Form1.Designer.cs", "src/Form1.resx"]
    assert set(diff.changed_files) == {"src/Form1.cs", "src/Form1.Designer.cs", "src/Form1.resx"}  # still deployed
    assert diff.merge_base_sha == repo.git("merge-base", "main", "feature")

    # The verification material that goes with it.
    monkeypatch.setattr(review_material_service, "ignored_file_patterns", lambda: IGNORED)
    project = Project(id=1, slug="p", name="P", repository_path=str(repo.path))
    demand = Demand(id=1, project_id=1, title="t", description=diff.diff_text, analyzed_commit=head_sha)
    material = review_material_service.build_review_material(project, demand, diff.changed_files)
    assert "ValorNovo" in material
    assert "SEGREDO_DO_DESIGNER" not in material and "RESX_GERADO" not in material


# --- Context pieces -----------------------------------------------------------------------------

def test_hunk_lines_are_numbered_on_both_sides():
    (hunk,) = parse_hunks("diff --git a/x b/x\n@@ -3,3 +3,4 @@\n a\n-b\n+c\n+d\n e\n")
    assert [(l.tipo, l.linha_antiga, l.linha_nova) for l in hunk.linhas] == [
        (" ", 3, 3), ("-", 4, None), ("+", None, 4), ("+", None, 5), (" ", 5, 6),
    ]
    assert hunk.linhas_adicionadas == [4, 5] and hunk.linhas_removidas == [4]


def test_a_deleted_file_is_listed_but_not_analyzed(tmp_path):
    contexto = _pr(tmp_path, {"db/PR_CONSULTA.sql": P_TARGET, "README.md": "x\n"}, {"db/PR_CONSULTA.sql": None, "README.md": "y\n"})
    assert contexto.arquivos_removidos == ["db/PR_CONSULTA.sql"]
    assert [a.caminho for a in contexto.arquivos] == ["README.md"]


def test_a_rule_example_runs_as_a_new_file():
    contexto = analysis.analyze_snippet("exemplo.sql", P_TARGET)
    (element,) = contexto.elementos()
    assert (element.nome, element.situacao) == ("dbo.PR_CONSULTA", "elemento_novo")
    assert contexto.arquivos[0].linhas_adicionadas == list(range(1, 9))
