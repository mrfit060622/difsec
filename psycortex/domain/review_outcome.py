"""PLANO-DIFSEC E6 — what the rules and the AI found in a PR, consolidated for the human reviewer.

Defined by the tech lead on 2026-10-24: the decision on a PR is always a human's, taken in
PsyCortex. Nothing here approves or rejects anything. `recommend` applies the plan's E6 pseudocode
only to tell the reviewer what the findings point to — "the rules would reject this" — and that is
what difsec.ExecucaoReview.Decisao records from E6 on; the human's own decision goes next to it
(DecisaoHumana). The AI's considerations never weigh in the recommendation: they are comments.

Also the texts DifSec shows on the PR: one comment per finding, in the plan's format (rule,
element, line, situation, problem, how to fix), and the summary at the top with the counts.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass

RECOMENDA_REPROVAR = "REPROVADA"
RECOMENDA_COMENTARIOS = "APROVADA COM COMENTARIOS"
RECOMENDA_APROVAR = "APROVADA"

ORIGEM_REGRA = "regra"
ORIGEM_IA = "ia"
# The severity of an AI consideration in difsec.Achado: never more than a comment.
SEVERIDADE_IA = "comentario"

# Severities that get a comment of their own on the PR; debt only shows in the summary's counts.
SEVERIDADES_COMENTADAS = ("bloqueante", "exige_correcao", "aviso")
ORDEM_SEVERIDADE = ("bloqueante", "exige_correcao", "aviso", "divida", SEVERIDADE_IA)

ROTULO_SEVERIDADE = {
    "bloqueante": "Bloqueante",
    "exige_correcao": "Exige correção",
    "aviso": "Aviso",
    "divida": "Dívida",
    SEVERIDADE_IA: "Comentário da IA",
}

ROTULO_RECOMENDACAO = {
    RECOMENDA_REPROVAR: "as regras apontam para reprovar",
    RECOMENDA_COMENTARIOS: "as regras não apontam para reprovar; há comentários a considerar",
    RECOMENDA_APROVAR: "as regras não encontraram nada a corrigir",
}

MARCA_RESUMO = "<!-- difsec:resumo -->"
_MARCA_ACHADO = "<!-- difsec:achado {chave} -->"


@dataclass(frozen=True)
class OutcomeFinding:
    """A difsec.Achado row of one review, plus whether an approved suppression covers it."""

    origem: str
    severidade: str
    arquivo: str
    mensagem: str
    regra_id: str | None = None
    regra_versao: int | None = None
    linha: int | None = None
    elemento: str | None = None
    situacao: str | None = None
    # Who approved the difsec:ignore that covers this finding (convencao rules only); None when
    # nothing approved covers it.
    suprimido_por: str | None = None
    # A difsec:ignore covers it but no reviewer approved it yet.
    supressao_pendente: bool = False

    @property
    def reprova(self) -> bool:
        """Whether, by the plan's pseudocode, this finding alone points to rejecting the PR."""
        if self.origem != ORIGEM_REGRA:
            return False
        if self.severidade == "bloqueante":
            return True
        return self.severidade == "exige_correcao" and self.suprimido_por is None


def recommend(findings: list[OutcomeFinding]) -> str:
    """E6 task 2, as a recommendation to the human — never a decision."""
    if any(f.reprova for f in findings):
        return RECOMENDA_REPROVAR
    if any(f.origem == ORIGEM_IA or f.severidade in ("aviso", "exige_correcao") for f in findings):
        return RECOMENDA_COMENTARIOS
    return RECOMENDA_APROVAR


def count_by_severity(findings: list[OutcomeFinding]) -> dict[str, int]:
    counts = Counter(f.severidade for f in findings)
    return {s: counts.get(s, 0) for s in ORDEM_SEVERIDADE}


def finding_key(f: OutcomeFinding) -> str:
    """Stable across re-analyses of the same code: a finding that persists keeps its PR comment,
    one that disappears gets its comment resolved."""
    raw = "|".join([f.regra_id or "", f.arquivo, f.elemento or "", f.situacao or "", str(f.linha or "")])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def finding_marker(f: OutcomeFinding) -> str:
    return _MARCA_ACHADO.format(chave=finding_key(f))


def marker_key(content: str) -> str | None:
    """The finding key a PR comment carries, if it is one of DifSec's finding comments."""
    start = content.find("<!-- difsec:achado ")
    if start < 0:
        return None
    end = content.find(" -->", start)
    return content[start + len("<!-- difsec:achado "):end].strip() if end > start else None


def needs_comment(f: OutcomeFinding) -> bool:
    return f.origem == ORIGEM_REGRA and f.severidade in SEVERIDADES_COMENTADAS


def format_finding(f: OutcomeFinding, remediacao: str = "", referencia: str | None = None) -> str:
    """E6 task 4: regra, elemento, linha, situação, problema e como corrigir — always all six."""
    alvo = f.elemento or f.arquivo
    linha = f"linha {f.linha}" if f.linha else "sem linha"
    como_corrigir = remediacao.strip() or "ver a especificação da regra."
    if referencia:
        como_corrigir = f"{como_corrigir} Padrão aceito: {referencia}."
    linhas = [
        f"**[{f.regra_id}] {ROTULO_SEVERIDADE.get(f.severidade, f.severidade)} — {alvo} ({linha})**",
        "",
        f"Situação: {f.situacao or 'não informada'}",
        f"Problema: {f.mensagem}",
        f"Como corrigir: {como_corrigir}",
    ]
    if f.suprimido_por:
        linhas += ["", f"Suprimido por `difsec:ignore`, aprovado por {f.suprimido_por}."]
    elif f.supressao_pendente:
        linhas += ["", "Há um `difsec:ignore` para este achado, pendente da aprovação de um revisor do PR."]
    linhas += [
        "",
        "_Achado das regras do DifSec, para orientar o revisor. A decisão sobre o PR é humana, no PsyCortex._",
        finding_marker(f),
    ]
    return "\n".join(linhas)


def format_summary(
    findings: list[OutcomeFinding], commit: str | None, demanda_id: int, supressoes_pendentes: int = 0,
) -> str:
    """E6 task 6: the comment at the top of the PR."""
    counts = count_by_severity(findings)
    recomendacao = recommend(findings)
    suprimidos = sum(1 for f in findings if f.suprimido_por)
    linhas = [
        "**DifSec — análise técnica concluída**" + (f" (commit `{commit[:8]}`)" if commit else ""),
        "",
        "Esta análise orienta o revisor. Ela não aprova nem reprova o PR: a decisão é humana, tomada no "
        f"PsyCortex (demanda #{demanda_id}).",
        "",
        "| Severidade | Achados |",
        "| --- | --- |",
        *[f"| {ROTULO_SEVERIDADE[s]} | {counts[s]} |" for s in ORDEM_SEVERIDADE],
        "",
        f"Leitura das regras: {ROTULO_RECOMENDACAO[recomendacao]}.",
    ]
    if suprimidos or supressoes_pendentes:
        linhas.append(f"Supressões: {suprimidos} aprovada(s), {supressoes_pendentes} pendente(s) da aprovação de um revisor.")
    if counts["divida"]:
        linhas.append("Dívida: código antigo que o PR não alterou. Não tem comentário próprio.")
    linhas += ["", MARCA_RESUMO]
    return "\n".join(linhas)
