"""PLANO-DIFSEC E4 — OBR-01, "Procedure com transação exige TRY/CATCH e ROLLBACK" (Anexo A).

Per procedure (only `sql_proc` elements: triggers, functions and loose scripts never reach here),
for every BEGIN TRAN the sidecar reported (CodeElement.dados["transacao"], no new parse):

- outside the TRY of any TRY/CATCH -> violation "transação fora de BEGIN TRY";
- inside one, but no enclosing TRY/CATCH has a ROLLBACK in its CATCH -> violation "CATCH sem
  ROLLBACK". A ROLLBACK under an IF in the CATCH counts; an outer TRY/CATCH whose CATCH rolls back
  protects a transaction of an inner TRY (Anexo A's visitor).

Each violation carries the procedure's own situation, so the catalog decides its effect
(bloqueante for elemento_novo/elemento_alterado, divida for elemento_nao_tocado).

Only for new or changed procedures that open a transaction, and never a rejection — situations the
catalog has no severity for, which E2 treats as `aviso`:

- `recomendacao`: no THROW in the CATCH, no SET XACT_ABORT ON, no IF @@TRANCOUNT > 0 /
  IF XACT_STATE() <> 0 before the ROLLBACK — each switched on by RegraParametro
  recomendacoes_aviso;
- `sql_dinamico`: a BEGIN TRAN inside a string run as dynamic SQL, which a parser cannot judge
  (for the database specialist).
"""

from __future__ import annotations

from psycortex.domain.diff_context import ELEMENTO_ALTERADO, ELEMENTO_NOVO, CodeElement
from psycortex.domain.rule_catalog import AnalysisContext, Rule, RuleFinding

REGRA_ID = "OBR-01"
RECOMENDACAO = "recomendacao"
SQL_DINAMICO = "sql_dinamico"

# What each entry of recomendacoes_aviso switches on, recognized by keyword.
_THROW, _XACT_ABORT, _GUARD = "throw", "xact_abort", "guard"
_KEYWORDS = {_THROW: ("THROW",), _XACT_ABORT: ("XACT_ABORT",), _GUARD: ("@@TRANCOUNT", "XACT_STATE")}
_SITUACOES_DO_PR = (ELEMENTO_NOVO, ELEMENTO_ALTERADO)


def _recommendations(config: Rule) -> set[str]:
    raw = config.parametros.get("recomendacoes_aviso")
    if raw is None:
        return set(_KEYWORDS)
    entries = [raw] if isinstance(raw, str) else [str(e) for e in raw]
    return {key for key, words in _KEYWORDS.items() if any(w in e.upper() for e in entries for w in words)}


class ObrigatoriaTransacaoTryCatch:
    regra_id = REGRA_ID

    def verificar(self, contexto: AnalysisContext, config: Rule) -> list[RuleFinding]:
        recommendations = _recommendations(config)
        findings: list[RuleFinding] = []
        for arquivo in contexto.arquivos:
            for element in arquivo.elementos:
                if element.tipo == "sql_proc":
                    findings += _procedure(element, recommendations)
        return findings


def _finding(element: CodeElement, linha: int, situacao: str, mensagem: str) -> RuleFinding:
    return RuleFinding(arquivo=element.arquivo, mensagem=mensagem, situacao=situacao, linha=linha, elemento=element.nome)


def _procedure(element: CodeElement, recommendations: set[str]) -> list[RuleFinding]:
    facts = element.dados.get("transacao") or {}
    transactions = facts.get("transacoes") or []
    findings = []
    for t in transactions:
        if not t["dentro_try"]:
            findings.append(_finding(
                element, t["linha"], element.situacao,
                f"{element.nome}: BEGIN TRAN na linha {t['linha']} está fora de BEGIN TRY — um erro deixa a "
                "transação aberta, segurando locks e com dados parciais.",
            ))
        elif not t["protegida"]:
            findings.append(_finding(
                element, t["linha"], element.situacao,
                f"{element.nome}: o BEGIN CATCH (linha {t['catch_linha']}) da transação aberta na linha {t['linha']} "
                "não faz ROLLBACK — depois de um erro a transação continua aberta.",
            ))

    if element.situacao not in _SITUACOES_DO_PR:
        return findings  # legacy left as it is: only its debt, no recommendations

    for d in facts.get("sql_dinamico") or []:
        findings.append(_finding(
            element, d["linha"], SQL_DINAMICO,
            f"{element.nome}: BEGIN TRAN dentro de SQL dinâmico (linha {d['linha']}: {d['trecho']}) — o parser não "
            "avalia esse texto; o especialista de banco precisa conferir TRY/CATCH e ROLLBACK.",
        ))

    if not transactions:
        return findings
    protecting_catches = {t["catch_linha"]: t for t in transactions if t["protegida"]}
    for linha, t in sorted(protecting_catches.items()):
        if _THROW in recommendations and not t["catch_tem_throw"]:
            findings.append(_finding(
                element, linha, RECOMENDACAO,
                f"{element.nome}: recomendação — o BEGIN CATCH da linha {linha} não relança o erro com THROW; quem "
                "chamou a procedure não fica sabendo da falha.",
            ))
        if _GUARD in recommendations and not t["rollback_protegido"]:
            findings.append(_finding(
                element, linha, RECOMENDACAO,
                f"{element.nome}: recomendação — no BEGIN CATCH da linha {linha}, proteja o ROLLBACK com "
                "IF @@TRANCOUNT > 0 (ou IF XACT_STATE() <> 0).",
            ))
    if _XACT_ABORT in recommendations and not facts.get("xact_abort_on"):
        findings.append(_finding(
            element, element.linha_inicio, RECOMENDACAO,
            f"{element.nome}: recomendação — a procedure abre transação sem SET XACT_ABORT ON.",
        ))
    return findings
