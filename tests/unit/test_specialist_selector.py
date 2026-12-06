"""ADR-0033: routing must match whole words/phrases, not bare substrings — a plain
`keyword in haystack` check false-triggered on real demands: "manual" (documentation-architect)
matching inside "manualmente" (a fixed phrase every pasted-diff demand's description always
contains), and "cd"/"ci" (devops-engineer) matching inside "cd_nif"/"cd_tp_pessoa"-style SQL
column names common in this codebase's actual domain.
"""

from __future__ import annotations

from psycortex.application.specialist_selector import matches_keyword, select_specialists
from psycortex.domain.entities import Demand, SpecialistDefinition


def test_matches_keyword_does_not_match_a_bare_substring():
    assert matches_keyword("revisão via diff colado manualmente", "manual") is False
    assert matches_keyword("where cd_nif = 1 and cd_tp_pessoa = 2", "cd") is False
    assert matches_keyword("where cd_nif = 1", "ci") is False


def test_matches_keyword_still_matches_the_standalone_word():
    assert matches_keyword("consulte o manual do usuário", "manual") is True
    assert matches_keyword("rodamos o pipeline de cd em produção", "cd") is True


def test_matches_keyword_matches_a_multi_word_phrase():
    assert matches_keyword("abriu uma pull request para revisão", "pull request") is True
    assert matches_keyword("pull-request-like text without the real phrase", "pull request") is False


def test_select_specialists_does_not_route_documentation_architect_on_pasted_diff_trigger_phrase():
    """The exact real-world false positive this fix closes."""
    documentation_architect = SpecialistDefinition(
        id=1, project_id=1, key="documentation-architect", role="Arquiteto de Documentação",
        system_prompt_body="x", trigger_keywords=["document", "docs", "readme", "documentation", "documento", "documentacao", "manual"],
    )
    demand = Demand(
        id=1, project_id=1, title="Correção #4 — revisão de código (diff colado)",
        description="Revisão de código via diff colado manualmente: nenhum repositório foi consultado para esta demanda.",
    )
    assert select_specialists(demand, [documentation_architect]) == []


def test_select_specialists_does_not_route_devops_engineer_on_sql_column_names():
    """The exact real-world false positive this fix closes: "cd" inside "cd_nif"/"cd_tp_pessoa"."""
    devops_engineer = SpecialistDefinition(
        id=1, project_id=1, key="devops-engineer", role="Engenheiro DevOps", system_prompt_body="x",
        trigger_keywords=["deploy", "pipeline", "ci", "cd", "release", "rollback", "infrastructure", "implantacao", "producao", "infraestrutura"],
    )
    demand = Demand(
        id=1, project_id=1, title="Faixas de Renda - BMG",
        description="WHERE T1.CD_NIF = @CD_NIF AND T2.CD_TP_CADASTRAL = 0 AND T4.CD_TP_PESSOA = 'F'",
    )
    assert select_specialists(demand, [devops_engineer]) == []


def test_select_specialists_still_routes_a_genuine_standalone_match():
    database_engineer = SpecialistDefinition(
        id=1, project_id=1, key="database-engineer", role="Engenheiro de Banco de Dados", system_prompt_body="x",
        trigger_keywords=["database", "schema", "migration", "query", "index", "sql", "table", "banco de dados", "esquema", "migracao", "consulta", "indice", "tabela"],
    )
    demand = Demand(id=1, project_id=1, title="Faixas de Renda - BMG", description="Ajuste na tabela de apontamentos de risco via SQL.")
    assert select_specialists(demand, [database_engineer]) == [database_engineer]
