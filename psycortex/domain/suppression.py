"""Anexo A, "Supressão": a comment `-- difsec:ignore <RegraId> motivo: <texto>` in the code.

Only `convencao` rules can be suppressed. For an `obrigatoria` rule (OBR-01, OBR-02) the comment is
ignored and the attempt itself becomes a finding (E4) — application/rule_catalog_service.py:apply_rule.
For a `convencao` rule (E6, application/suppression_service.py) it becomes a difsec.Supressao row,
pending until any reviewer of the PR approves it on Azure Repos, and valid for its element while
the comment stays in the code. Without a motivo, or naming a rule the catalog doesn't have, it is
invalid and only shows as a finding.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from psycortex.domain.diff_context import CodeElement

SUPRESSAO_IGNORADA = "supressao_ignorada"
SUPRESSAO_INVALIDA = "supressao_invalida"
# Supressao.Elemento is NOT NULL: a comment outside any element speaks for the whole file.
ARQUIVO_INTEIRO = "(arquivo)"

# The lookahead keeps `difsec:ignore motivo: x` (no RegraId) from reading "MOTIVO" as the rule.
_COMMENT = re.compile(r"difsec\s*:\s*ignore\b[ \t]*(?!motivo\s*:)([A-Za-z0-9_-]*)[ \t]*(?:motivo\s*:\s*(.*))?", re.IGNORECASE)


@dataclass(frozen=True)
class SuppressionComment:
    linha: int
    regra_id: str  # as written, upper-cased; "" when missing
    motivo: str


@dataclass
class Suppression:
    """A difsec.Supressao row."""

    regra_id: str
    arquivo: str
    elemento: str
    motivo: str
    pr_id: str
    aprovado_por: str | None = None
    aprovado_em: datetime | None = None
    ativa: bool = True
    supressao_id: int | None = None

    @property
    def aprovada(self) -> bool:
        return self.aprovado_em is not None


def find_suppressions(conteudo: str) -> list[SuppressionComment]:
    found = []
    for numero, texto in enumerate(conteudo.splitlines(), start=1):
        match = _COMMENT.search(texto)
        if match:
            motivo = (match.group(2) or "").strip().removesuffix("*/").strip()
            found.append(SuppressionComment(numero, match.group(1).upper(), motivo))
    return found


def suppression_target(elements: list[CodeElement], linha: int) -> CodeElement | None:
    """The element a comment speaks for: the one containing it, or else the next one below it,
    when nothing but other lines outside any element sit in between (a header comment)."""
    containing = [e for e in elements if e.contem(linha)]
    if containing:
        return min(containing, key=lambda e: e.linha_fim - e.linha_inicio)
    below = sorted((e for e in elements if e.linha_inicio > linha), key=lambda e: e.linha_inicio)
    if not below:
        return None
    following = below[0]
    if any(linha < e.linha_fim < following.linha_inicio for e in elements):
        return None
    return following
