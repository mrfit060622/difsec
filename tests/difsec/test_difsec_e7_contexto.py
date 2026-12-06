"""PLANO-DIFSEC E7 — a smaller context for the model: only the hunks, the rules' findings as facts,
no hunk reviewed twice, a token budget, and nothing sensitive in any prompt.

Synthetic repositories and the real parsing sidecar; a throwaway SQLite (tests/conftest.py refuses
the real database); fake AI providers. The quality side (recall) is measured on the golden subset,
not here.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from psycortex.application import demand_service
from psycortex.application import review_context_service as rc
from psycortex.application import rule_catalog_service as catalog
from psycortex.application.rules.obr01_transacao import ObrigatoriaTransacaoTryCatch
from psycortex.domain.ports import BatchAIProvider, CompletionRequest, CompletionResult
from psycortex.infrastructure.db import models as m
from psycortex.infrastructure.db import repository_provider
from psycortex.infrastructure.db.repository_provider import SqlRepositoryProvider
from psycortex.infrastructure.db.rule_catalog_repository import SqlRuleCatalogRepository
from psycortex.infrastructure.llm import masking_provider
from psycortex.infrastructure.parsing.analyzer_sidecar import analyzer_path
from tests.difsec.test_difsec_e4_obr01 import _db, _proc, _Repo

needs_sidecar = pytest.mark.skipif(
    shutil.which("git") is None or shutil.which("dotnet") is None or not analyzer_path().is_file(),
    reason="git/sidecar indisponível",
)

NOVA = _proc("    BEGIN TRAN;\n    UPDATE dbo.T SET A = 1;\n    COMMIT;\n", name="dbo.PR_NOVA")


def _cs(method_body: str, other: str = "            return 1;") -> str:
    return (
        "namespace N\n{\n    public class C\n    {\n        public int Primeiro()\n        {\n"
        f"{other}\n        }}\n\n" + "\n".join("        // linha neutra" for _ in range(80)) +
        "\n\n        public int Segundo()\n        {\n" f"{method_body}\n        }}\n    }}\n}}\n"
    )


@pytest.fixture
def env(monkeypatch):
    factory = _db()
    monkeypatch.setattr(repository_provider, "SessionLocal", factory)
    monkeypatch.setattr(catalog, "_cache", catalog._RulesCache())
    monkeypatch.setattr(catalog, "CHECKERS", {"OBR-01": ObrigatoriaTransacaoTryCatch()})
    with factory() as s:
        repo = SqlRuleCatalogRepository(s)
        repo.set_config("ContextoReduzidoE7", "true")
        repo.set_config("OrcamentoTokensPr", "0")
        s.commit()
    return factory


def _demand(factory, repo_path: Path, base: str, head: str, description: str = "Revisão\n\nDiff:\n```diff\n(diff antigo)\n```") -> int:
    with factory() as s:
        project = s.query(m.ProjectModel).filter_by(slug="p").one_or_none()
        if project is None:
            project = m.ProjectModel(slug="p", name="P", repository_path=str(repo_path))
            s.add(project)
            s.flush()
        project.repository_path = str(repo_path)
        demand = m.DemandModel(project_id=project.id, title="Revisão de código", description=description, status="pending",
                               base_commit=base, analyzed_commit=head)
        s.add(demand)
        s.commit()
        return demand.id


def _prepare(factory, demand_id: int, pr_id: str = "77"):
    with factory() as s:
        repos = SqlRepositoryProvider()
        repos._session = s
        demand = repos.demands.get(demand_id)
        reduced = rc.prepare(repos, repos.projects.get_by_id(demand.project_id), demand, pr_id)
        s.commit()
        return reduced


def _record(factory, reduced) -> None:
    with factory() as s:
        repos = SqlRepositoryProvider()
        repos._session = s
        rc.record_reviewed(repos, reduced)
        s.commit()


# --- Off by default -----------------------------------------------------------------------------

def test_without_the_switch_nothing_changes(env, tmp_path):
    with env() as s:
        SqlRuleCatalogRepository(s).set_config("ContextoReduzidoE7", "false")
        s.commit()
    demand_id = _demand(env, tmp_path, "a" * 40, "b" * 40)
    with env() as s:
        repos = SqlRepositoryProvider()
        repos._session = s
        demand = repos.demands.get(demand_id)
        assert demand_service._maybe_reduce_review_context(repos, repos.projects.get_by_id(demand.project_id), demand) is None
        assert repos.demands.get(demand_id).description.endswith("(diff antigo)\n```")


# --- Only the hunks, with the signature; facts; ignored files ---------------------------------

@needs_sidecar
def test_only_the_hunks_go_with_their_signature_and_the_rules_findings_as_facts(env, tmp_path):
    repo = _Repo(tmp_path / "r")
    base = repo.commit({"src/C.cs": _cs("            return 2;"), "bin/gerado.dll": "x"})
    repo.git("checkout", "-q", "-b", "feature")
    head = repo.commit({"src/C.cs": _cs("            return 3;"), "db/nova.sql": NOVA, "bin/gerado.dll": "y"})
    reduced = _prepare(env, _demand(env, repo.path, base, head))

    diff = reduced.description.split("\nDiff:\n", 1)[1]
    assert "-            return 2;" in diff and "+            return 3;" in diff
    assert "metodo C.Segundo" in diff  # the hunk is headed by the method that contains it
    assert "public int Primeiro()" not in diff  # >30 lines away: not context of the change
    assert "bin/gerado.dll" not in diff and "bin/gerado.dll" not in reduced.material  # ArquivosIgnorados
    # The rule's finding is a fact the model is told not to repeat — never code to review again.
    assert "Fatos já confirmados pelas regras do catálogo" in reduced.material and "não os repita" in reduced.material
    assert "[OBR-01] bloqueante — db/nova.sql" in reduced.material
    # The changed procedure goes whole, normalized; its hunks in the diff keep a short context.
    assert "Procedure alterada, inteira e normalizada: dbo.PR_NOVA" in reduced.material


@needs_sidecar
def test_no_whole_changed_file_goes_to_the_model(env, tmp_path):
    big = "\n".join(f"        public int M{i}() {{ return {i}; }}" for i in range(400))
    content = lambda v: "namespace N\n{\n    public class C\n    {\n" + big + f"\n        public int Alvo() {{ return {v}; }}\n    }}\n}}\n"
    repo = _Repo(tmp_path / "r")
    base = repo.commit({"src/C.cs": content(1)})
    repo.git("checkout", "-q", "-b", "feature")
    head = repo.commit({"src/C.cs": content(2)})
    reduced = _prepare(env, _demand(env, repo.path, base, head))
    assert "M10()" not in reduced.description and "M10()" not in reduced.material
    assert "return 2;" in reduced.description


# --- Incremental review ---------------------------------------------------------------------------

@needs_sidecar
def test_a_new_push_changing_one_line_reviews_only_that_hunk(env, tmp_path):
    repo = _Repo(tmp_path / "r")
    base = repo.commit({"src/C.cs": _cs("            return 2;", other="            return 1;")})
    repo.git("checkout", "-q", "-b", "feature")
    first = repo.commit({"src/C.cs": _cs("            return 20;", other="            return 10;")})
    reduced = _prepare(env, _demand(env, repo.path, base, first))
    assert len(reduced.hunks) == 2 and reduced.hunks_ja_revisados == 0
    _record(env, reduced)

    second = repo.commit({"src/C.cs": _cs("            return 21;", other="            return 10;")})  # one line
    again = _prepare(env, _demand(env, repo.path, base, second))
    assert len(again.hunks) == 1 and again.hunks_ja_revisados == 1
    diff = again.description.split("\nDiff:\n", 1)[1]
    assert "+            return 21;" in diff and "return 10;" not in diff
    assert "1 trecho(s) deste PR já revisado(s)" in again.description

    other_pr = _prepare(env, _demand(env, repo.path, base, second), pr_id="78")
    assert len(other_pr.hunks) == 2  # the cache is per PR


def test_a_hunks_hash_ignores_where_it_sits_and_follows_its_changed_lines():
    from psycortex.domain.diff_context import DiffHunk, DiffLine

    def hunk(start: int, added: str, context: str = "ctx") -> DiffHunk:
        return DiffHunk(start, 1, start, 2, [DiffLine(" ", context, start, start), DiffLine("+", added, None, start + 1)])

    assert rc.hunk_hash("a.cs", hunk(10, "x = 1;")) == rc.hunk_hash("a.cs", hunk(500, "x = 1;", context="outro"))
    assert rc.hunk_hash("a.cs", hunk(10, "x = 1;")) != rc.hunk_hash("a.cs", hunk(10, "x = 2;"))
    assert rc.hunk_hash("a.cs", hunk(10, "x = 1;")) != rc.hunk_hash("b.cs", hunk(10, "x = 1;"))


# --- Budget ------------------------------------------------------------------------------------

@needs_sidecar
def test_past_the_budget_the_review_is_summarized_and_flagged(env, tmp_path):
    with env() as s:
        SqlRuleCatalogRepository(s).set_config("OrcamentoTokensPr", "1000")
        s.commit()
    repo = _Repo(tmp_path / "r")
    base = repo.commit({"db/nova.sql": "-- vazio\n"})
    repo.git("checkout", "-q", "-b", "feature")
    head = repo.commit({"db/nova.sql": "GO\n".join(NOVA.replace("dbo.PR_NOVA", f"dbo.PR_NOVA_{i}") for i in range(30))})
    reduced = _prepare(env, _demand(env, repo.path, base, head))
    assert reduced.avisos == ["PR grande demais"]
    assert "PR grande demais" in reduced.description and "OrcamentoTokensPr" in reduced.description
    assert "Fatos já confirmados" in reduced.material  # the facts always stay


# --- Nothing sensitive reaches a model ------------------------------------------------------------

class _Recorder:
    def __init__(self):
        self.requests: list[CompletionRequest] = []

    def complete(self, request: CompletionRequest) -> CompletionResult:
        self.requests.append(request)
        return CompletionResult(text="ok", model="fake", stop_reason="end_turn", usage={}, raw_response={})


SENSIVEL = (
    'strConn = "Server=db;User ID=" & u & ";Password=" & "Segredo#2026" & ";"\n'
    "conn = \"Data Source=x;Pwd=OutraSenha!;\"\n"
    "cliente CPF 123.456.789-09, CNPJ 12.345.678/0001-90, joao.silva@cliente.com.br, (11) 98765-4321\n"
    "token sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAAAAAA\n"
)


def test_no_secret_or_personal_data_reaches_the_model():
    inner = _Recorder()
    provider = masking_provider.masked(inner)
    prefix = "Você é o revisor. Contato do time: time@empresa.com.br."
    provider.complete(CompletionRequest(system_prompt=prefix + " Regras.", user_message=SENSIVEL, cacheable_system_prefix=prefix))
    [sent] = inner.requests
    everything = sent.system_prompt + sent.user_message + (sent.cacheable_system_prefix or "")
    for value in ("Segredo#2026", "OutraSenha!", "123.456.789-09", "12.345.678/0001-90", "joao.silva@cliente.com.br",
                  "98765-4321", "sk-ant-api03", "time@empresa.com.br"):
        assert value not in everything
    for marker in ("[SENHA_CONNECTION_STRING]", "[CPF]", "[CNPJ]", "[EMAIL]", "[TELEFONE]"):
        assert marker in everything
    assert sent.system_prompt.startswith(sent.cacheable_system_prefix)  # caching still works


def test_code_that_only_looks_like_data_is_left_alone():
    text = "WHERE ID_PESSOA = 12345678901 AND @Password = @p AND x = 'a@b'"
    assert masking_provider.mask_sensitive(text) == (text, [])


def test_every_provider_the_container_builds_is_masked(monkeypatch):
    from psycortex import container

    monkeypatch.setattr(container.get_settings(), "ai_provider", "claude_bridge")
    assert isinstance(container.get_ai_provider(), masking_provider.MaskingAIProvider)


def test_a_batch_provider_stays_a_batch_provider_and_its_batches_are_masked():
    class _Batch(_Recorder):
        def __init__(self):
            super().__init__()
            self.batches = []

        def submit_batch(self, requests):
            self.batches.append(requests)

        def poll_batch(self, batch_id):
            return None

        def fetch_batch_results(self, batch_id):
            return {}

    from psycortex.domain.ports import BatchCompletionRequest

    inner = _Batch()
    provider = masking_provider.masked(inner)
    assert isinstance(provider, BatchAIProvider)
    provider.submit_batch([BatchCompletionRequest("1", CompletionRequest(system_prompt="s", user_message="cpf 123.456.789-09"))])
    assert "[CPF]" in inner.batches[0][0].request.user_message
