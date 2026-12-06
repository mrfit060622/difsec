"""PLANO-DIFSEC E6 — consolidation, messages, suppression and the human decision on Azure DevOps.

As the tech lead defined it on 2026-10-24: the decision on a PR is always a human's, in PsyCortex.
The rules and the AI only inform it; DifSec carries the human decision out on Azure DevOps (the
existing flow: PR comment, evidence on the work items, PR completion), never on its own.

Covers, besides the plan's criteria as adjusted by that definition:
- the analysis status is about the analysis, never `failed` for findings, never "approved";
- nothing reaches a real PR with the switches off (both off by default), and publishing the
  analysis is a different permission from carrying out the decision;
- duplicate processing, safe retries and divergence between the two platforms.

Azure DevOps is always a fake here; nothing touches the real database or a real PR.
"""

from __future__ import annotations

import re
import shutil
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from psycortex.application import (
    azure_devops_integration_service as integration,
    demand_service,
    review_baseline_service as baseline,
    review_outcome_service as outcome_service,
    review_publication_service as publication,
    rule_catalog_service as catalog,
)
from psycortex.application.rules.obr01_transacao import ObrigatoriaTransacaoTryCatch
from psycortex.domain.entities import DocumentArtifact
from psycortex.domain.enums import DocType
from psycortex.domain.review_outcome import (
    MARCA_RESUMO,
    OutcomeFinding,
    finding_marker,
    format_finding,
    format_summary,
    recommend,
)
from psycortex.domain.rule_catalog import Rule, RuleFinding
from psycortex.infrastructure.db import catalog_seed_e2 as seed
from psycortex.infrastructure.db import models as m
from psycortex.infrastructure.db.difsec_models import AcaoAzureModel, AchadoModel, ExecucaoReviewModel, SupressaoModel
from psycortex.infrastructure.db import repository_provider
from psycortex.infrastructure.db.repository_provider import SqlRepositoryProvider
from psycortex.infrastructure.db.rule_catalog_repository import SqlRuleCatalogRepository
from psycortex.infrastructure.parsing.analyzer_sidecar import analyzer_path
from psycortex.infrastructure.security import credential_store
from tests.difsec.test_difsec_e4_obr01 import _db, _proc, _Repo

needs_sidecar = pytest.mark.skipif(
    shutil.which("git") is None or shutil.which("dotnet") is None or not analyzer_path().is_file(),
    reason="git/sidecar indisponível (dotnet publish -c Release -o sidecar/bin)",
)

ANALYZED = "a" * 40
NEWER = "b" * 40
AZURE_URL = "https://dev.azure.com/acme-org/AcmeProject/_git/LegacyApp"


# --- Fakes and fixtures --------------------------------------------------------------------------

class FakeAzure:
    """Azure DevOps as the integration sees it: one PR, its threads, statuses and calls."""

    def __init__(self, status: str = "active", source_commit: str = ANALYZED, reviewers: list[dict] | None = None):
        self.pr = {"id": 77, "status": status, "source_commit": source_commit, "reviewers": reviewers or []}
        self.threads: list[dict] = []
        self.statuses: list[tuple[str, str]] = []
        self.calls: list[str] = []
        self.completed: list[str] = []
        self.votes: list[tuple[str, int]] = []
        self.attachments: list[int] = []
        self.fail_vote = 0

    # reads
    def get_repository_pull_request(self, organization, project, repository, pull_request_id):
        self.calls.append("get_pr")
        return dict(self.pr)

    def list_pull_request_threads(self, organization, project, repository_id, pull_request_id):
        self.calls.append("threads")
        return [dict(t, comments=[dict(c) for c in t["comments"]]) for t in self.threads]

    # writes
    def _new_thread(self, text, file_path=None, line=None):
        thread = {"id": len(self.threads) + 1, "status": "active", "file": file_path, "line": line,
                  "comments": [{"id": 1, "content": text}]}
        self.threads.append(thread)
        return thread["id"]

    def post_pull_request_comment(self, organization, project, repository_id, pull_request_id, markdown_text):
        self.calls.append("comment")
        self._new_thread(markdown_text)

    def create_pull_request_thread(self, organization, project, repository_id, pull_request_id, markdown_text, file_path=None, line=None):
        self.calls.append("thread")
        return self._new_thread(markdown_text, file_path, line)

    def update_pull_request_comment(self, organization, project, repository_id, pull_request_id, thread_id, comment_id, markdown_text):
        self.calls.append("update")
        self.threads[thread_id - 1]["comments"][0]["content"] = markdown_text

    def set_pull_request_thread_status(self, organization, project, repository_id, pull_request_id, thread_id, status):
        self.calls.append(f"thread_status:{status}")
        self.threads[thread_id - 1]["status"] = status

    def create_pull_request_status(self, organization, project, repository_id, pull_request_id, state, description, genre, name, target_url=None):
        assert (genre, name) == ("difsec", "review")
        self.calls.append(f"status:{state}")
        self.statuses.append((state, description))

    def upload_work_item_attachment(self, organization, project, file_name, content_bytes):
        self.calls.append("upload")
        return f"https://fake/{file_name}"

    def link_attachment_to_work_item(self, organization, project, work_item_id, attachment_url, comment):
        self.calls.append("link")
        self.attachments.append(work_item_id)

    def complete_pull_request(self, organization, project, repository_id, pull_request_id, last_merge_source_commit):
        self.calls.append("complete")  # must never be called: DifSec doesn't complete or merge PRs
        self.completed.append(last_merge_source_commit)

    def get_authenticated_user_id(self, organization):
        self.calls.append("whoami")
        return "pat-user-id"

    def vote_pull_request(self, organization, project, repository_id, pull_request_id, reviewer_id, vote):
        self.calls.append("vote")
        if self.fail_vote:
            self.fail_vote -= 1
            raise RuntimeError("503 Service Unavailable")
        self.votes.append((reviewer_id, vote))

    @property
    def writes(self) -> list[str]:
        return [c for c in self.calls if c not in ("get_pr", "threads", "whoami")]


@pytest.fixture
def env(monkeypatch):
    """A throwaway database with both schemas, every module pointed at it, and a fake Azure.
    The provider's own SessionLocal is replaced, so no module — listed here or not — can ever
    reach the real database."""
    factory = _db()
    monkeypatch.setattr(repository_provider, "SessionLocal", factory)
    monkeypatch.setattr(catalog, "_cache", catalog._RulesCache())
    monkeypatch.setattr(catalog, "CHECKERS", {"OBR-01": ObrigatoriaTransacaoTryCatch()})
    fake = FakeAzure()
    for module in (integration, publication):
        monkeypatch.setattr(module, "get_azure_devops_client", lambda: fake)
    monkeypatch.setattr(integration.evidence_report_service, "build_evidence_report", lambda project, demand: ("evidencia.html", b"<html/>"))

    class Env:
        pass

    e = Env()
    e.factory, e.azure = factory, fake
    return e


def _switch(env, chave: str, valor: str = "true") -> None:
    with env.factory() as s:
        SqlRuleCatalogRepository(s).set_config(chave, valor)
        s.commit()


def _pr_demand(env, *, status: str = "needs_human_review", approved_by: str | None = None, rejected_by: str | None = None,
               repo_path: Path | None = None, base: str | None = None, head: str = ANALYZED, verdicts: list[dict] | None = None,
               consolidated: str = "aprovado_com_recomendacoes") -> int:
    with env.factory() as s:
        project = m.ProjectModel(slug="p", name="P", github_repo=AZURE_URL, repository_path=str(repo_path) if repo_path else None)
        s.add(project)
        s.flush()
        demand = m.DemandModel(
            project_id=project.id, title="Revisão de código: feature → develop", description="", status=status,
            base_commit=base, analyzed_commit=head, external_reference_key="azure_devops:pr:repo-guid:77",
            external_reference={"system": "azure_devops", "repository_id": "repo-guid", "pull_request_id": 77, "work_item_ids": [456, 789]},
        )
        s.add(demand)
        s.flush()
        run = m.PipelineRunModel(demand_id=demand.id, started_at=datetime(2026, 10, 24, 9), status=status)
        s.add(run)
        s.flush()
        s.add(m.PipelineStageModel(pipeline_run_id=run.id, stage_type="committee", round_number=1,
                                   started_at=datetime(2026, 10, 24, 9), finished_at=datetime(2026, 10, 24, 9, 5)))
        s.add(m.CommitteeDecisionModel(
            pipeline_run_id=run.id, round_number=1, change_types=["git_diff_review"], consolidated_verdict=consolidated,
            summary="", individual_verdicts=verdicts or [],
            approved_by=approved_by, approved_at=datetime(2026, 10, 24, 10) if approved_by else None,
            approval_justification="ok" if approved_by else None,
            rejected_by=rejected_by, rejected_at=datetime(2026, 10, 24, 10) if rejected_by else None,
            rejection_justification="Fora do padrão." if rejected_by else None,
        ))
        s.add(m.DocumentArtifactModel(project_id=project.id, demand_id=demand.id, doc_type=str(DocType.COMMITTEE_OPINION),
                                      title="Parecer técnico", source_markdown="# Parecer"))
        s.commit()
        return demand.id


def _project_and_demand(env, demand_id: int):
    with env.factory() as s:
        provider = SqlRepositoryProvider()
        provider._session = s
        demand = provider.demands.get(demand_id)
        return provider.projects.get_by_id(demand.project_id), demand


DOC = DocumentArtifact(id=1, project_id=1, demand_id=1, doc_type=DocType.COMMITTEE_OPINION, title="Parecer técnico", source_markdown="# Parecer")


def _actions(env) -> dict[str, tuple[str, int]]:
    with env.factory() as s:
        # Chave: demanda:<id>:rodada:<id>:<aprovacao|reprovacao>:<ação>
        return {a.chave.split(":", 5)[-1]: (a.estado, a.tentativas) for a in s.execute(select(AcaoAzureModel)).scalars()}


# --- 1. The technical recommendation: rules only, the AI never rejects --------------------------

def _f(severidade: str, origem: str = "regra", **kw) -> OutcomeFinding:
    return OutcomeFinding(origem=origem, severidade=severidade, arquivo="db/p.sql", mensagem="m", regra_id="R-1", **kw)


@pytest.mark.parametrize("findings, expected", [
    ([_f("bloqueante")], "REPROVADA"),
    ([_f("exige_correcao")], "REPROVADA"),
    ([_f("exige_correcao", supressao_pendente=True)], "REPROVADA"),
    ([_f("exige_correcao", suprimido_por="dev5")], "APROVADA COM COMENTARIOS"),
    # A suppression never lifts a blocking finding (only convencao rules accept one at all).
    ([_f("bloqueante", suprimido_por="dev5")], "REPROVADA"),
    ([_f("aviso")], "APROVADA COM COMENTARIOS"),
    ([_f("comentario", origem="ia")], "APROVADA COM COMENTARIOS"),
    ([_f("divida")], "APROVADA"),
    ([], "APROVADA"),
])
def test_the_recommendation_follows_the_plans_pseudocode(findings, expected):
    assert recommend(findings) == expected


def test_every_finding_message_carries_rule_element_line_situation_problem_and_fix():
    f = OutcomeFinding(origem="regra", severidade="bloqueante", arquivo="db/p.sql", regra_id="OBR-01", regra_versao=1,
                       linha=42, elemento="dbo.usp_AtualizaCliente", situacao="elemento_alterado",
                       mensagem="BEGIN TRANSACTION fora de BEGIN TRY.")
    texto = format_finding(f, "Envolver a transação em BEGIN TRY ... END TRY e fazer ROLLBACK no BEGIN CATCH.", "Anexo A, OBR-01")
    assert texto.startswith("**[OBR-01] Bloqueante — dbo.usp_AtualizaCliente (linha 42)**")
    assert "Situação: elemento_alterado" in texto
    assert "Problema: BEGIN TRANSACTION fora de BEGIN TRY." in texto
    assert "Como corrigir: Envolver a transação em BEGIN TRY ... END TRY e fazer ROLLBACK no BEGIN CATCH. Padrão aceito: Anexo A, OBR-01." in texto
    assert "a decisão sobre o pr é humana" in texto.lower()
    assert finding_marker(f) in texto
    # The rules don't reject: a blocking finding is labeled by severity, never "Reprovado".
    assert "Reprovado" not in texto


def test_the_summary_counts_by_severity_and_says_it_is_not_a_decision():
    texto = format_summary([_f("bloqueante"), _f("aviso"), _f("aviso"), _f("divida"), _f("comentario", origem="ia")], ANALYZED, 9)
    assert "| Bloqueante | 1 |" in texto and "| Aviso | 2 |" in texto and "| Dívida | 1 |" in texto
    assert "| Comentário da IA | 1 |" in texto and "| Exige correção | 0 |" in texto
    assert "não aprova nem reprova o PR" in texto and "demanda #9" in texto
    assert MARCA_RESUMO in texto


def test_the_ai_is_recorded_as_origem_ia_and_never_turns_into_a_rejection(env):
    verdicts = [{
        "specialist_id": 1, "specialist_key": "database-engineer", "status": "reprovado", "findings": "Índice ausente em T.",
        "risks": "Lock escalation.", "recommendations": "nenhum", "justification": "", "confidence": None,
    }]
    demand_id = _pr_demand(env, consolidated="reprovado", verdicts=verdicts)
    execucao_id = baseline.record_review_execution(demand_id)
    with env.factory() as s:
        rows = s.execute(select(AchadoModel).where(AchadoModel.execucao_id == execucao_id)).scalars().all()
        review = s.get(ExecucaoReviewModel, execucao_id)
    assert [(r.origem, r.regra_id, r.elemento, r.severidade) for r in rows] == [("ia", None, "database-engineer", "comentario")]
    assert "Índice ausente" in rows[0].mensagem and "Lock escalation" in rows[0].mensagem and "nenhum" not in rows[0].mensagem
    # The committee said "reprovado"; the recommendation only counts it as a comment.
    assert review.decisao == "APROVADA COM COMENTARIOS"
    assert review.decisao_humana is None


def test_the_human_decision_is_recorded_next_to_the_recommendation(env):
    demand_id = _pr_demand(env, status="completed", approved_by="dev9")
    execucao_id = baseline.record_review_execution(demand_id)
    with env.factory() as s:
        review = s.get(ExecucaoReviewModel, execucao_id)
    assert (review.decisao, review.decisao_humana, review.decidido_por) == ("APROVADA", "APROVADA", "dev9")

    other = _pr_demand_second(env, status="rejected", rejected_by="dev5")
    with env.factory() as s:
        review = s.get(ExecucaoReviewModel, baseline.record_review_execution(other))
    assert (review.decisao_humana, review.decidido_por) == ("REPROVADA", "dev5")


def _pr_demand_second(env, **kw) -> int:
    with env.factory() as s:
        s.query(m.DemandModel).update({"external_reference_key": None})
        s.query(m.ProjectModel).update({"slug": "p-old"})
        s.commit()
    return _pr_demand(env, **kw)


# --- 2. Suppression: convencao only, pending until a reviewer approves the PR -------------------

class _ConvencaoChecker:
    """A stand-in `convencao` rule (SQL-PROC-001 only gets its checker in E14): one finding per
    procedure the PR adds or changes."""

    regra_id = "CONV-T"

    def verificar(self, contexto, config):
        return [
            RuleFinding(arquivo=a.caminho, mensagem=f"{e.nome} fora da convenção.", situacao=e.situacao, linha=e.linha_inicio, elemento=e.nome)
            for a in contexto.arquivos for e in a.elementos if e.situacao in ("elemento_novo", "elemento_alterado")
        ]


def _with_convencao_rule(env, monkeypatch) -> None:
    data = dict(next(r for r in seed.RULES if r["id"] == "SQL-PROC-001"))
    data.update(id="CONV-T", status="ativa", severidade={
        "elemento_novo": "exige_correcao", "elemento_alterado": "exige_correcao", "elemento_nao_tocado": "divida",
    })
    rule = Rule.from_json(data)
    rule.versao, rule.atualizado_por = 1, "teste"
    with env.factory() as s:
        SqlRuleCatalogRepository(s).write_rule(rule)
        s.commit()
    monkeypatch.setattr(catalog, "CHECKERS", {"OBR-01": ObrigatoriaTransacaoTryCatch(), "CONV-T": _ConvencaoChecker()})
    monkeypatch.setattr(catalog, "_cache", catalog._RulesCache())


def _reviewed_pr(env, tmp_path: Path, files: dict[str, str], base_files: dict[str, str] | None = None, **kw) -> int:
    repo = _Repo(tmp_path)
    base_sha = repo.commit(base_files or {"README.md": "x\n"})
    repo.git("checkout", "-q", "-b", "feature")
    head_sha = repo.commit(files)
    demand_id = _pr_demand(env, repo_path=repo.path, base=base_sha, head=head_sha, **kw)
    baseline.record_review_execution(demand_id)
    catalog.check_review(demand_id)
    return demand_id


def _suppressions(env) -> list[tuple]:
    with env.factory() as s:
        return [(r.regra_id, r.arquivo, r.elemento, r.motivo, r.aprovado_por, r.ativa) for r in s.execute(select(SupressaoModel)).scalars()]


def _outcome(demand_id: int) -> dict:
    return outcome_service.demand_outcome(demand_id)


PROC_OK = _proc("    SELECT 1;\n", name="dbo.PR_CONV")


@needs_sidecar
def test_exige_correcao_without_an_approved_suppression_points_to_rejecting(tmp_path, env, monkeypatch):
    _with_convencao_rule(env, monkeypatch)
    demand_id = _reviewed_pr(env, tmp_path, {"db/conv.sql": "-- difsec:ignore CONV-T motivo: integração legada\n" + PROC_OK})

    assert _suppressions(env) == [("CONV-T", "db/conv.sql", "dbo.PR_CONV", "integração legada", None, True)]
    result = _outcome(demand_id)
    [finding] = [f for f in result["achados"] if f["regra_id"] == "CONV-T"]
    assert finding["severidade"] == "exige_correcao" and finding["supressao_pendente"] and not finding["suprimido_por"]
    assert result["recomendacao_tecnica"] == "REPROVADA" and result["supressoes_pendentes"] == 1


@needs_sidecar
def test_a_reviewers_approval_on_the_pr_approves_the_suppression(tmp_path, env, monkeypatch):
    _with_convencao_rule(env, monkeypatch)
    demand_id = _reviewed_pr(env, tmp_path, {"db/conv.sql": "-- difsec:ignore CONV-T motivo: integração legada\n" + PROC_OK})

    env.azure.pr["reviewers"] = [{"name": "Autor", "unique_name": "autor@x", "vote": 0}, {"name": "R", "unique_name": "dev5@x", "vote": -5}]
    assert publication.refresh_suppression_votes(demand_id) == 0  # waiting for author is not an approval
    assert _outcome(demand_id)["recomendacao_tecnica"] == "REPROVADA"

    # Any reviewer approving counts — the tech lead too, even as the PR's author.
    env.azure.pr["reviewers"] = [{"name": "Tech lead", "unique_name": "dev9@x", "vote": 10}]
    assert publication.refresh_suppression_votes(demand_id) == 1
    result = _outcome(demand_id)
    [finding] = [f for f in result["achados"] if f["regra_id"] == "CONV-T"]
    assert finding["suprimido_por"] == "dev9@x"
    assert result["recomendacao_tecnica"] == "APROVADA COM COMENTARIOS"
    with env.factory() as s:
        assert s.get(ExecucaoReviewModel, result["execucao_id"]).decisao == "APROVADA COM COMENTARIOS"


@needs_sidecar
def test_an_approved_suppression_holds_for_the_element_until_the_comment_leaves_the_code(tmp_path, env, monkeypatch):
    _with_convencao_rule(env, monkeypatch)
    with_comment = "-- difsec:ignore CONV-T motivo: integração legada\n" + PROC_OK
    first = _reviewed_pr(env, tmp_path / "a", {"db/conv.sql": with_comment})
    with env.factory() as s:
        SqlRuleCatalogRepository(s).approve_pending_suppressions("77", "dev5", datetime(2026, 10, 24))
        s.commit()
    assert catalog.check_review(first) is not None

    # A later PR changes the same procedure and keeps the comment: still suppressed.
    later = _pr_demand_second_repo(env, tmp_path / "b", {"db/conv.sql": with_comment}, {"db/conv.sql": with_comment.replace("SELECT 1", "SELECT 2")})
    [finding] = [f for f in _outcome(later)["achados"] if f["regra_id"] == "CONV-T"]
    assert finding["suprimido_por"] == "dev5"

    # And a PR that removes the comment ends it.
    removed = _pr_demand_second_repo(env, tmp_path / "c", {"db/conv.sql": with_comment}, {"db/conv.sql": PROC_OK.replace("SELECT 1", "SELECT 3")})
    [finding] = [f for f in _outcome(removed)["achados"] if f["regra_id"] == "CONV-T"]
    assert not finding["suprimido_por"]
    assert [a for *_, a in _suppressions(env)] == [False]


@needs_sidecar
def test_a_review_that_is_not_a_pr_never_touches_suppressions(tmp_path, env, monkeypatch):
    """A golden-set (or pasted-diff) review reads old commits: it must neither end a suppression
    that still holds today nor create one."""
    _with_convencao_rule(env, monkeypatch)
    with env.factory() as s:
        s.add(SupressaoModel(regra_id="CONV-T", arquivo="db/conv.sql", elemento="dbo.PR_CONV", motivo="real", pr_id="77",
                             aprovado_por="dev5", aprovado_em=datetime(2026, 10, 1), ativa=True))
        s.commit()
    demand_id = _reviewed_pr(env, tmp_path, {"db/conv.sql": "-- difsec:ignore CONV-T motivo: outro\n" + PROC_OK.replace("SELECT 1", "SELECT 9")},
                             base_files={"db/conv.sql": PROC_OK})
    with env.factory() as s:  # turn it into a non-PR review and check it again
        s.get(m.DemandModel, demand_id).external_reference = None
        s.commit()
    with env.factory() as s:
        s.query(SupressaoModel).delete()
        s.add(SupressaoModel(regra_id="CONV-T", arquivo="db/conv.sql", elemento="dbo.PR_CONV", motivo="real", pr_id="77",
                             aprovado_por="dev5", aprovado_em=datetime(2026, 10, 1), ativa=True))
        s.commit()
    repo = _Repo(tmp_path / "sem-comentario")
    base_sha = repo.commit({"db/conv.sql": "-- difsec:ignore CONV-T motivo: real\n" + PROC_OK})
    repo.git("checkout", "-q", "-b", "feature")
    head_sha = repo.commit({"db/conv.sql": PROC_OK.replace("SELECT 1", "SELECT 2")})  # comment removed
    with env.factory() as s:
        d = s.get(m.DemandModel, demand_id)
        d.base_commit, d.analyzed_commit = base_sha, head_sha
        s.get(m.ProjectModel, d.project_id).repository_path = str(repo.path)
        s.commit()
    catalog.check_review(demand_id)
    assert _suppressions(env) == [("CONV-T", "db/conv.sql", "dbo.PR_CONV", "real", "dev5", True)]


def _pr_demand_second_repo(env, path: Path, base_files: dict, files: dict) -> int:
    with env.factory() as s:
        s.query(m.DemandModel).update({"external_reference_key": None})
        s.query(m.ProjectModel).update({"slug": m.ProjectModel.slug + "-old"})
        s.commit()
    return _reviewed_pr(env, path, files, base_files)


@needs_sidecar
@pytest.mark.parametrize("comment, motivo", [
    ("-- difsec:ignore CONV-T\n", "falta o motivo"),
    ("-- difsec:ignore NAO-EXISTE motivo: qualquer\n", "não existe no catálogo"),
    ("-- difsec:ignore motivo: sem regra\n", "falta o RegraId"),
])
def test_an_invalid_suppression_is_a_finding_and_suppresses_nothing(tmp_path, env, monkeypatch, comment, motivo):
    _with_convencao_rule(env, monkeypatch)
    demand_id = _reviewed_pr(env, tmp_path, {"db/conv.sql": comment + PROC_OK})
    assert _suppressions(env) == []
    result = _outcome(demand_id)
    [invalid] = [f for f in result["achados"] if f["situacao"] == "supressao_invalida"]
    assert invalid["severidade"] == "aviso" and motivo in invalid["mensagem"]
    assert result["recomendacao_tecnica"] == "REPROVADA"  # the CONV-T finding still stands


@needs_sidecar
@pytest.mark.parametrize("regra", ["OBR-01", "OBR-02"])
def test_a_suppression_of_a_mandatory_rule_is_ignored_and_flagged(tmp_path, env, monkeypatch, regra):
    monkeypatch.setattr(catalog, "CHECKERS", {
        "OBR-01": ObrigatoriaTransacaoTryCatch(), "OBR-02": __import__(
            "psycortex.application.rules.obr02_compatibilidade", fromlist=["x"]).ObrigatoriaCompatibilidade2016(),
    })
    body = "    BEGIN TRAN;\n    COMMIT;\n" if regra == "OBR-01" else "    SELECT STRING_AGG(A, ',') FROM dbo.T;\n"
    demand_id = _reviewed_pr(env, tmp_path, {"db/p.sql": f"-- difsec:ignore {regra} motivo: legado\n" + _proc(body)})
    assert _suppressions(env) == []
    result = _outcome(demand_id)
    assert any(f["situacao"] == "supressao_ignorada" and f["regra_id"] == regra for f in result["achados"])
    assert any(f["severidade"] == "bloqueante" and f["regra_id"] == regra for f in result["achados"])
    assert result["recomendacao_tecnica"] == "REPROVADA"


# --- 3. The analysis on the PR: status, summary, comments ---------------------------------------

@needs_sidecar
def test_with_publishing_off_nothing_reaches_the_pr(tmp_path, env):
    demand_id = _reviewed_pr(env, tmp_path, {"db/p.sql": _proc("    BEGIN TRAN;\n    COMMIT;\n")})
    assert publication.publish_started(demand_id) is False
    assert publication.publish_analysis(demand_id) is False
    assert publication.publish_failed(demand_id, "x") is False
    assert env.azure.writes == []


@needs_sidecar
def test_the_analysis_is_published_without_ever_failing_the_pr_for_findings(tmp_path, env):
    _switch(env, "PublicarNoAzure")
    legado = _proc("    BEGIN TRAN;\n    UPDATE dbo.T SET A = 1;\n    COMMIT;\n", name="dbo.PR_LEGADO", xact_abort=False)
    demand_id = _reviewed_pr(
        env, tmp_path,
        {"db/legado.sql": "-- revisado\n" + legado, "db/nova.sql": _proc("    BEGIN TRAN;\n    COMMIT;\n", name="dbo.PR_NOVA")},
        base_files={"db/legado.sql": legado},
    )

    assert publication.publish_analysis(demand_id) is True
    [(state, description)] = env.azure.statuses
    assert state == "succeeded" and "Não é aprovação" in description and "1 bloqueante" in description
    summary, *inline = env.azure.threads
    assert MARCA_RESUMO in summary["comments"][0]["content"] and summary["file"] is None
    # One comment per finding the PR is responsible for, anchored at its line; debt only in the summary.
    assert [(t["file"], t["line"]) for t in inline] == [("db/nova.sql", 5)]
    assert "[OBR-01] Bloqueante — dbo.PR_NOVA (linha 5)" in inline[0]["comments"][0]["content"]
    assert "| Dívida | 1 |" in summary["comments"][0]["content"]


@needs_sidecar
def test_republishing_updates_instead_of_duplicating_and_resolves_what_is_gone(tmp_path, env):
    _switch(env, "PublicarNoAzure")
    demand_id = _reviewed_pr(env, tmp_path, {"db/nova.sql": _proc("    BEGIN TRAN;\n    COMMIT;\n", name="dbo.PR_NOVA")})
    publication.publish_analysis(demand_id)
    publication.publish_analysis(demand_id)
    assert len(env.azure.threads) == 2  # the summary and the one finding, each posted once
    assert env.azure.calls.count("thread") == 2

    with env.factory() as s:
        s.query(AchadoModel).filter(AchadoModel.origem == "regra").delete()
        s.commit()
    publication.publish_analysis(demand_id)
    assert env.azure.threads[1]["status"] == "fixed"
    assert env.azure.calls.count("thread") == 2


@needs_sidecar
def test_an_analysis_that_could_not_run_is_an_error_status_not_a_verdict(tmp_path, env):
    _switch(env, "PublicarNoAzure")
    demand_id = _pr_demand(env)
    assert publication.publish_started(demand_id) is True
    assert publication.publish_failed(demand_id, "RuntimeError") is True
    assert [s for s, _ in env.azure.statuses] == ["pending", "error"]


# --- 4. Carrying out the human decision on Azure DevOps ------------------------------------------

def _approve(env, demand_id: int) -> str | None:
    project, demand = _project_and_demand(env, demand_id)
    return integration.post_approval_evidence(project, demand, DOC)


def test_with_the_decision_switch_off_nothing_is_done_on_azure(env):
    _switch(env, "PublicarNoAzure")  # publishing the analysis doesn't authorize carrying out a decision
    demand_id = _pr_demand(env, status="completed", approved_by="dev9")
    assert _approve(env, demand_id) == integration.DESLIGADO
    assert env.azure.calls == []


def test_a_valid_human_approval_is_carried_out_once_as_a_vote_never_a_merge(env):
    _switch(env, "ExecutarDecisaoNoAzure")
    demand_id = _pr_demand(env, status="completed", approved_by="dev9")
    assert _approve(env, demand_id) is None
    assert env.azure.attachments == [456, 789]
    # The approval is the PAT identity's vote 10 — DifSec never completes or merges the PR.
    assert env.azure.votes == [("pat-user-id", 10)]
    assert env.azure.completed == [] and "complete" not in env.azure.calls
    assert sum("aprovada por dev9" in t["comments"][0]["content"] for t in env.azure.threads) == 1
    assert _actions(env) == {
        "evidencia_work_item:456": ("concluida", 1), "evidencia_work_item:789": ("concluida", 1),
        "comentario_aprovacao": ("concluida", 1), "voto_aprovacao": ("concluida", 1),
    }

    # A repeated request (double click, retry) repeats nothing.
    writes = list(env.azure.writes)
    assert _approve(env, demand_id) is None
    assert env.azure.writes == writes


def test_without_a_valid_human_decision_nothing_is_done(env):
    _switch(env, "ExecutarDecisaoNoAzure")
    # The AI approved and the rules found nothing — still nobody decided.
    awaiting = _pr_demand(env, status="needs_human_review", consolidated="aprovado")
    assert "não há aprovação humana válida" in _approve(env, awaiting)
    reopened = _pr_demand_second(env, status="needs_human_review", approved_by="dev9")  # approved, then reopened
    assert "não há aprovação humana válida" in _approve(env, reopened)
    assert env.azure.calls == []


def test_a_failed_step_is_retried_alone_and_success_only_after_azure_confirms(env):
    _switch(env, "ExecutarDecisaoNoAzure")
    env.azure.fail_vote = 1
    demand_id = _pr_demand(env, status="completed", approved_by="dev9")
    error = _approve(env, demand_id)
    assert "voto_aprovacao: 503" in error
    assert _actions(env)["voto_aprovacao"] == ("falhou", 1)

    uploads, comments = env.azure.calls.count("upload"), env.azure.calls.count("comment")
    assert demand_service.resend_decision_to_azure_devops(demand_id) is None
    assert env.azure.votes == [("pat-user-id", 10)]
    assert (env.azure.calls.count("upload"), env.azure.calls.count("comment")) == (uploads, comments)
    assert _actions(env)["voto_aprovacao"] == ("concluida", 2)


def test_a_failed_resend_is_recorded_on_the_demand(env):
    _switch(env, "ExecutarDecisaoNoAzure")
    env.azure.fail_vote = 5
    demand_id = _pr_demand(env, status="completed", approved_by="dev9")
    pendente = demand_service.resend_decision_to_azure_devops(demand_id)
    assert "voto_aprovacao: 503" in pendente
    with env.factory() as s:
        assert "voto_aprovacao: 503" in s.get(m.DemandModel, demand_id).evidence_post_error


def test_a_comment_already_on_the_pr_is_not_posted_again(env):
    _switch(env, "ExecutarDecisaoNoAzure")
    demand_id = _pr_demand(env, status="completed", approved_by="dev9")
    _approve(env, demand_id)
    with env.factory() as s:  # the ledger lost (or never saw) the comment's answer
        s.query(AcaoAzureModel).filter(AcaoAzureModel.tipo == "comentario_aprovacao").update({"estado": "falhou"})
        s.commit()
    assert _approve(env, demand_id) is None
    assert env.azure.calls.count("comment") == 1


@pytest.mark.parametrize("pr, reason", [
    ({"status": "active", "source_commit": NEWER}, "recebeu commits depois da análise"),
    ({"status": "abandoned"}, "abandonado"),
    ({"status": "completed", "source_commit": NEWER}, "concluído no Azure DevOps com outro commit"),
])
def test_a_pr_changed_completed_or_abandoned_before_the_decision_is_left_alone(env, pr, reason):
    _switch(env, "ExecutarDecisaoNoAzure")
    env.azure.pr.update(pr)
    demand_id = _pr_demand(env, status="completed", approved_by="dev9")
    error = _approve(env, demand_id)
    assert error.startswith("Divergência") and reason in error
    assert env.azure.writes == []
    assert _actions(env) == {"voto_aprovacao": ("bloqueada", 1)}


def test_a_pr_already_completed_with_the_analyzed_code_gets_no_vote(env):
    _switch(env, "ExecutarDecisaoNoAzure")
    env.azure.pr["status"] = "completed"
    demand_id = _pr_demand(env, status="completed", approved_by="dev9")
    assert _approve(env, demand_id) is None
    assert env.azure.votes == [] and "complete" not in env.azure.calls


def test_a_human_rejection_is_recorded_on_the_pr_and_never_completes_or_approves_it(env):
    _switch(env, "ExecutarDecisaoNoAzure")
    demand_id = _pr_demand(env, status="rejected", rejected_by="dev5")
    project, demand = _project_and_demand(env, demand_id)
    assert integration.post_rejection_notice(project, demand, "dev5", "Fora do padrão.") is None
    assert integration.post_rejection_notice(project, demand, "dev5", "Fora do padrão.") is None
    assert "complete" not in env.azure.calls and env.azure.votes == [] and env.azure.calls.count("comment") == 1
    assert "reprovada por dev5" in env.azure.threads[0]["comments"][0]["content"]

    env.azure.pr["status"] = "completed"  # merged on Azure DevOps meanwhile
    other = _pr_demand_second(env, status="rejected", rejected_by="dev5")
    project, demand = _project_and_demand(env, other)
    assert "Divergência: o PR já está concluído" in integration.post_rejection_notice(project, demand, "dev5", "x")


def test_a_later_analysis_never_overwrites_the_human_decision(env):
    demand_id = _pr_demand(env, status="rejected", rejected_by="dev5", consolidated="aprovado")
    baseline.record_review_execution(demand_id)
    baseline.record_review_execution(demand_id)  # re-recorded (a later analysis of the same review)
    with env.factory() as s:
        review = s.query(ExecucaoReviewModel).filter(ExecucaoReviewModel.demanda_id == demand_id).one()
        assert (review.decisao_humana, review.decidido_por) == ("REPROVADA", "dev5")
        assert s.get(m.DemandModel, demand_id).status == "rejected"


def test_two_concurrent_claims_of_the_same_action_let_only_one_through(env):
    with env.factory() as s:
        provider = SqlRepositoryProvider()
        provider._session = s
        stale = datetime(2000, 1, 1)
        assert provider.difsec.claim_azure_action("k", 1, "77", "voto_aprovacao", ANALYZED, stale) is True
        s.commit()
        assert provider.difsec.claim_azure_action("k", 1, "77", "voto_aprovacao", ANALYZED, stale) is False
        provider.difsec.finish_azure_action("k", "falhou", "x")
        s.commit()
        assert provider.difsec.claim_azure_action("k", 1, "77", "voto_aprovacao", ANALYZED, stale) is True
        provider.difsec.finish_azure_action("k", "concluida")
        s.commit()
        assert provider.difsec.claim_azure_action("k", 1, "77", "voto_aprovacao", ANALYZED, datetime(2100, 1, 1)) is False


def test_of_two_simultaneous_decisions_only_one_proceeds(env):
    demand_id = _pr_demand(env)
    with env.factory() as s:
        provider = SqlRepositoryProvider()
        provider._session = s
        assert provider.demands.transition_status(demand_id, "needs_human_review", "running") is True
        assert provider.demands.transition_status(demand_id, "needs_human_review", "running") is False


# --- 6. The Azure DevOps token is never in the code or the database -----------------------------

def test_the_azure_devops_token_can_never_be_stored_in_the_database():
    assert "AZURE_DEVOPS_PAT" not in credential_store.CREDENTIAL_SETTINGS_FIELDS
    with pytest.raises(ValueError, match="não pode ser gravado no banco"):
        credential_store.set_credential(None, "AZURE_DEVOPS_PAT", "x")


_TOKEN_ASSIGNMENT = re.compile(r"""(azure_devops_pat|AZURE_DEVOPS_PAT)\s*[:=]\s*["'][A-Za-z0-9]{20,}["']""")
_AZURE_PAT_SHAPE = re.compile(r"\b[a-z0-9]{52}\b")  # the classic Azure DevOps PAT: 52 base32-ish chars


def test_no_azure_devops_token_in_the_code():
    root = Path(__file__).resolve().parents[1]
    offenders = []
    for path in [*root.glob("psycortex/**/*.py"), *root.glob("tests/**/*.py"), *root.glob("sidecar/DifSec.Analyzer/**/*.cs")]:
        if any(part in ("node_modules", ".venv", "__pycache__") for part in path.parts):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if _TOKEN_ASSIGNMENT.search(text) or _AZURE_PAT_SHAPE.search(text):
            offenders.append(str(path.relative_to(root)))
    assert offenders == []
