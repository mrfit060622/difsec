"""PLANO-DIFSEC E2: the rule catalog — versioning and history, validation before publishing,
severity from the catalog, findings recorded with the rule version, export/import, and the
"Administrador do catálogo" profile, one test per acceptance criterion (plus the seed itself).

The checker used here is a test double wrapping E1's transaction heuristic
(golden_set_service.sql_transaction_problems); the real OBR-01 checker arrives with E4.
Never touches the real database — throwaway SQLite, `difsec` schema mapped away.
"""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from psycortex.application import golden_set_service
from psycortex.application import rule_catalog_service as catalog
from psycortex.domain.rule_catalog import (
    AnalysisContext,
    AnalyzedFile,
    CatalogPermissionError,
    CatalogValidationError,
    Rule,
    RuleFinding,
)
from psycortex.infrastructure.db import catalog_seed_e2 as seed
from psycortex.infrastructure.db import models as m
from psycortex.infrastructure.db.base import Base
from psycortex.infrastructure.db.difsec_models import DifSecBase, ExecucaoReviewModel
from psycortex.infrastructure.db.repository_provider import SqlRepositoryProvider
from psycortex.infrastructure.db.rule_catalog_repository import SqlRuleCatalogRepository
from psycortex.interface.api.routes_rule_catalog import router

ADMIN = "dev9"

_TRANSACTION_SQL = """CREATE PROCEDURE dbo.p
AS
BEGIN
    BEGIN TRANSACTION;
    UPDATE dbo.t SET a = 1;
    COMMIT TRANSACTION;
END
"""


class TransactionChecker:
    regra_id = "OBR-01"

    def verificar(self, contexto: AnalysisContext, config: Rule) -> list[RuleFinding]:
        return [
            RuleFinding(arquivo=f.caminho, linha=line, situacao=f.situacao, mensagem=problem)
            for f in contexto.arquivos
            for problem, line in golden_set_service.sql_transaction_problems(f.conteudo)
        ]


def _new_db():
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


def _use_db(monkeypatch, factory) -> None:
    class _Provider(SqlRepositoryProvider):
        def __enter__(self):
            self._session = factory()
            return self

    monkeypatch.setattr(catalog, "get_repository_provider", _Provider)
    catalog._cache.key, catalog._cache.rules = (), []


@pytest.fixture
def db(monkeypatch):
    factory = _new_db()
    _use_db(monkeypatch, factory)
    monkeypatch.setattr(catalog, "CHECKERS", {})
    return factory


@pytest.fixture
def with_checker(db, monkeypatch):
    monkeypatch.setitem(catalog.CHECKERS, "OBR-01", TransactionChecker())
    return db


def _context() -> AnalysisContext:
    return AnalysisContext(arquivos=[AnalyzedFile(caminho="db/p.sql", conteudo=_TRANSACTION_SQL)])


def _edited(regra_id: str, **changes) -> Rule:
    rule = catalog.get_rule(regra_id)
    for key, value in changes.items():
        setattr(rule, key, value)
    return rule


# --- Seed --------------------------------------------------------------------------------------

def test_seed_has_the_three_rules_of_anexo_a_with_valid_content(db):
    rules = {r.regra_id: r for r in catalog.list_rules()}
    assert {k: r.status for k, r in rules.items()} == {"OBR-01": "ativa", "OBR-02": "ativa", "SQL-PROC-001": "aviso"}
    for rule in rules.values():
        rule.validate()
        assert {e.tipo for e in rule.exemplos} == {"certo", "errado"}
    assert len([e for e in rules["OBR-01"].exemplos if e.tipo == "errado"]) == 4
    assert rules["OBR-02"].parametros["parser"] == "TSql130Parser"
    assert {i["item"] for i in rules["OBR-02"].parametros["itens_proibidos"]} >= {"STRING_AGG", "TRANSLATE", "GREATEST"}
    assert rules["SQL-PROC-001"].severidade["dispatcher"] == "ignorar"
    assert catalog.catalog_admins() == ["dev5", "dev9"]


def test_the_seeded_obr01_examples_pass_against_a_transaction_checker(with_checker):
    result = catalog.validate_examples(catalog.get_rule("OBR-01"))
    assert result.verificado and result.aprovada, [e for e in result.exemplos if not e.passou]


# --- Criterion 1: severity from the screen changes the next review, no deploy -----------------

def test_changing_the_severity_changes_the_next_check(with_checker):
    assert [f.severidade for f in catalog.check(_context())] == ["bloqueante"]

    outcome = catalog.save_rule(
        _edited("OBR-01", severidade={"elemento_novo": "bloqueante", "elemento_alterado": "aviso", "elemento_nao_tocado": "divida"}),
        ADMIN, "teste: rebaixar alterado para aviso",
    )
    assert outcome.publicada and outcome.rule.versao == 2
    assert [(f.severidade, f.regra_versao) for f in catalog.check(_context())] == [("aviso", 2)]

    catalog.save_rule(
        _edited("OBR-01", severidade={"elemento_novo": "bloqueante", "elemento_alterado": "ignorar"}), ADMIN, "ignorar alterado",
    )
    assert catalog.check(_context()) == []


def test_a_rule_in_aviso_status_only_comments(with_checker):
    catalog.save_rule(_edited("OBR-01", status="aviso"), ADMIN, "modo aviso")
    assert [f.severidade for f in catalog.check(_context())] == ["aviso"]


def test_an_inactive_rule_is_not_applied(with_checker):
    catalog.save_rule(_edited("OBR-01", status="inativa"), ADMIN, "desligar")
    assert catalog.check(_context()) == []


# --- Criterion 2: a version with a failing example cannot be activated ------------------------

def test_a_failing_example_holds_the_version_in_draft_and_the_last_published_one_stays(with_checker):
    rule = _edited("OBR-01")
    rule.exemplos[0].conteudo = _TRANSACTION_SQL  # the "certo" example is now wrong
    rule.severidade = {**rule.severidade, "elemento_alterado": "aviso"}
    outcome = catalog.save_rule(rule, ADMIN, "exemplo quebrado")

    assert outcome.status_pedido == "ativa"
    assert outcome.rule.status == "rascunho" and not outcome.publicada
    assert not outcome.validacao.aprovada
    failed = [e for e in outcome.validacao.exemplos if not e.passou]
    assert [e.tipo for e in failed] == ["certo"]
    # Still applying version 1 (bloqueante), not the draft's severity.
    assert [(f.severidade, f.regra_versao) for f in catalog.check(_context())] == [("bloqueante", 1)]


def test_publishing_needs_examples_of_both_kinds(with_checker):
    rule = _edited("OBR-01")
    rule.exemplos = [e for e in rule.exemplos if e.tipo == "errado"]
    assert catalog.save_rule(rule, ADMIN, "sem exemplo certo").rule.status == "rascunho"


def test_without_a_checker_the_examples_cannot_run_and_the_rule_is_not_applied(db):
    outcome = catalog.save_rule(_edited("OBR-02", nome="Compatibilidade com o SQL Server 2016 SP1"), ADMIN, "texto")
    assert not outcome.validacao.verificado and outcome.publicada
    assert catalog.check(_context()) == []


# --- Criterion 3: history shows who, when, what and why ---------------------------------------

def test_history_records_who_when_what_and_why(with_checker):
    catalog.save_rule(_edited("OBR-01", remediacao="Nova remediação."), ADMIN, "texto mais claro")
    catalog.save_rule(_edited("OBR-01", status="aviso"), "dev5", "período de adaptação")

    history = catalog.get_history("OBR-01")
    assert [(h.versao, h.alterado_por, h.motivo) for h in history] == [
        (3, "dev5", "período de adaptação"),
        (2, "dev9", "texto mais claro"),
        (1, seed.SEED_AUTHOR, "versão inicial"),
    ]
    assert all(h.alterado_em is not None for h in history)
    assert history[1].regra.remediacao == "Nova remediação." and history[2].regra.remediacao != "Nova remediação."
    assert history[0].regra.status == "aviso"


def test_the_reason_is_mandatory_and_an_unchanged_save_adds_no_version(with_checker):
    with pytest.raises(CatalogValidationError, match="motivo"):
        catalog.save_rule(_edited("OBR-01", nome="x"), ADMIN, "  ")
    outcome = catalog.save_rule(_edited("OBR-01"), ADMIN, "nada mudou")
    assert not outcome.alterada and outcome.rule.versao == 1
    assert catalog.get_history("OBR-01") == []


def test_invalid_rule_content_is_refused(db):
    with pytest.raises(CatalogValidationError, match="severidade"):
        catalog.save_rule(_edited("OBR-01", severidade={"elemento_novo": "gravissima"}), ADMIN, "x")


# --- Criterion 4: every stored finding references the rule version used -----------------------

def test_review_findings_are_stored_with_the_rule_version(with_checker):
    with with_checker() as s:
        project = m.ProjectModel(slug="p", name="P")
        s.add(project)
        s.flush()
        demand = m.DemandModel(project_id=project.id, title="Revisão de código", description="", status="completed")
        s.add(demand)
        s.flush()
        s.add(m.DemandFileArtifactModel(demand_id=demand.id, file_path="db/p.sql", source="pasted_diff", content=_TRANSACTION_SQL))
        review = ExecucaoReviewModel(pr_id=f"demanda-{demand.id}", commit_hash="0" * 40, decisao="REPROVADA", duracao_ms=1, demanda_id=demand.id)
        s.add(review)
        s.commit()
        demand_id, execucao_id = demand.id, review.execucao_id

    catalog.save_rule(_edited("OBR-01", remediacao="v2"), ADMIN, "versão 2")
    catalog.check_review(demand_id)
    catalog.check_review(demand_id)  # idempotent

    with with_checker() as s:
        stored = SqlRuleCatalogRepository(s).list_findings(execucao_id)
    assert [(f.regra_id, f.regra_versao, f.severidade, f.arquivo, f.linha) for f in stored] == [
        ("OBR-01", 2, "bloqueante", "db/p.sql", 4)
    ]


# --- Criterion 5: export + import elsewhere gives the same rules ------------------------------

def test_export_then_import_into_another_environment_gives_the_same_rules(with_checker, monkeypatch):
    catalog.save_rule(_edited("OBR-01", remediacao="Ajustada aqui."), ADMIN, "ajuste local")
    exported = json.loads(json.dumps(catalog.export_catalog()))
    source_rules = {r.regra_id: r.content_key() for r in catalog.list_rules()}

    other = _new_db()
    with other() as s:
        repo = SqlRuleCatalogRepository(s)
        repo.write_rule(Rule.from_json({**seed.RULES[0], "id": "SO-LA-001", "versao": 1}))  # extra rule there
        s.commit()
    _use_db(monkeypatch, other)

    items = {i.regra_id: i.resultado for i in catalog.import_catalog(exported, "dev5", "trazer do ambiente principal")}
    assert items == {"OBR-01": "atualizada", "OBR-02": "sem_mudanca", "SQL-PROC-001": "sem_mudanca"}
    imported = {r.regra_id: r.content_key() for r in catalog.list_rules() if r.regra_id in source_rules}
    assert imported == source_rules

    again = catalog.import_catalog(exported, "dev5", "de novo")
    assert {i.resultado for i in again} == {"sem_mudanca"}


def test_import_refuses_a_file_that_is_not_a_catalog_export(db):
    with pytest.raises(CatalogValidationError):
        catalog.import_catalog({"regras": []}, ADMIN, "x")


# --- Criterion 6: outside the admin profile nobody saves or activates --------------------------

def test_someone_outside_the_admin_profile_cannot_save_or_import(with_checker):
    with pytest.raises(CatalogPermissionError):
        catalog.save_rule(_edited("OBR-01", status="inativa"), "visitante", "tentativa")
    with pytest.raises(CatalogPermissionError):
        catalog.save_rule(_edited("OBR-01", status="inativa"), "", "sem nome")
    with pytest.raises(CatalogPermissionError):
        catalog.import_catalog(catalog.export_catalog(), "visitante", "tentativa")
    assert catalog.get_rule("OBR-01").status == "ativa" and catalog.get_rule("OBR-01").versao == 1
    # Names are matched ignoring case and surrounding spaces.
    assert catalog.save_rule(_edited("OBR-01", status="aviso"), "  Dev9 ", "ok").publicada


def test_api_refuses_writes_outside_the_admin_profile_and_reads_are_open(with_checker):
    app = FastAPI()
    app.include_router(router, prefix="/api")
    client = TestClient(app)

    rule = client.get("/api/catalog/rules/OBR-01").json()
    assert rule["versao"] == 1 and rule["tem_verificador"] is True
    assert client.get("/api/catalog/meta").json()["administradores"] == ["dev5", "dev9"]

    body = {"regra": {**rule, "status": "inativa"}, "alterado_por": "visitante", "motivo": "x"}
    assert client.put("/api/catalog/rules/OBR-01", json=body).status_code == 403
    assert client.post("/api/catalog/import", json={"catalogo": client.get("/api/catalog/export").json(),
                                                    "alterado_por": "visitante", "motivo": "x"}).status_code == 403

    saved = client.put("/api/catalog/rules/OBR-01", json={**body, "alterado_por": "dev5"}).json()
    assert saved["regra"]["status"] == "inativa" and saved["regra"]["versao"] == 2

    broken = {**rule, "exemplos": [{**rule["exemplos"][0], "conteudo": _TRANSACTION_SQL}, *rule["exemplos"][1:]]}
    validation = client.post("/api/catalog/rules/OBR-01/validate", json={"regra": broken}).json()
    assert validation["verificado"] and not validation["aprovada"]
    assert [h["versao"] for h in client.get("/api/catalog/rules/OBR-01/history").json()] == [2, 1]
