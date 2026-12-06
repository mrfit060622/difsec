"""PLANO-DIFSEC E2 — the rule catalog (Anexo A / Anexo B): every rule's adjustable part (texts,
status, severities per situation, parameters, right/wrong examples) lives in the database and is
edited through the "Regras" screen; only the detection itself is code — a RuleChecker registered
under the rule's RegraId (application/rule_catalog_service.py).

`Rule.to_json()` is the catalog's exchange format (export/import and RegraHistorico.ConteudoJson):
Anexo A's own JSON shape, plus `versao` and `exemplos`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from psycortex.domain.diff_context import CodeElement, DiffHunk, NewCall, element_at

TIPOS = ("obrigatoria", "convencao")
STATUS = ("rascunho", "aviso", "ativa", "inativa")
# Statuses a review applies; a rule in any other status is skipped.
STATUS_EM_VIGOR = ("aviso", "ativa")
SEVERIDADES = ("bloqueante", "exige_correcao", "aviso", "divida", "ignorar")
TIPOS_EXEMPLO = ("certo", "errado")
# Anexo A's situations. A rule may add its own (SQL-PROC-001: variante_case_where, dispatcher).
SITUACOES = ("elemento_novo", "elemento_alterado", "elemento_nao_tocado", "chamada_nova")

_REGRA_ID = re.compile(r"^[A-Z][A-Z0-9-]{1,29}$")
_CHAVE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


class CatalogValidationError(ValueError):
    """A rule (or an import) that doesn't fit Anexo B's columns and constraints."""


class CatalogPermissionError(PermissionError):
    """Someone outside UsuariosAdminCatalogo tried to change the catalog."""


@dataclass
class RuleExample:
    tipo: str
    descricao: str
    conteudo: str
    exemplo_id: int | None = None


@dataclass
class Rule:
    regra_id: str
    nome: str
    categoria: str
    tipo: str
    alvo: list[str]
    descricao: str
    remediacao: str
    status: str
    versao: int = 0
    referencia: str | None = None
    parametros: dict[str, Any] = field(default_factory=dict)
    severidade: dict[str, str] = field(default_factory=dict)
    exemplos: list[RuleExample] = field(default_factory=list)
    atualizado_em: datetime | None = None
    atualizado_por: str = ""

    def validate(self) -> None:
        problems = []
        if not _REGRA_ID.match(self.regra_id or ""):
            problems.append("id: letras maiúsculas, números e hífen, até 30 caracteres (ex.: OBR-01)")
        for name, value, limit in (("nome", self.nome, 200), ("categoria", self.categoria, 50)):
            if not (value or "").strip():
                problems.append(f"{name} é obrigatório")
            elif len(value) > limit:
                problems.append(f"{name}: até {limit} caracteres")
        if self.tipo not in TIPOS:
            problems.append(f"tipo deve ser um de: {', '.join(TIPOS)}")
        if self.status not in STATUS:
            problems.append(f"status deve ser um de: {', '.join(STATUS)}")
        if not self.alvo:
            problems.append("alvo: informe ao menos um (ex.: sql_proc)")
        elif len(",".join(self.alvo)) > 100:
            problems.append("alvo: até 100 caracteres no total")
        for name, value in (("descricao", self.descricao), ("remediacao", self.remediacao)):
            if not (value or "").strip():
                problems.append(f"{name} é obrigatório")
        if self.referencia and len(self.referencia) > 400:
            problems.append("referencia: até 400 caracteres")
        for situacao, severidade in self.severidade.items():
            if not _CHAVE.match(situacao):
                problems.append(f"situação inválida: {situacao!r}")
            if severidade not in SEVERIDADES:
                problems.append(f"severidade de {situacao!r} deve ser uma de: {', '.join(SEVERIDADES)}")
        for chave in self.parametros:
            if not _CHAVE.match(chave):
                problems.append(f"parâmetro inválido: {chave!r}")
        for exemplo in self.exemplos:
            if exemplo.tipo not in TIPOS_EXEMPLO:
                problems.append(f"exemplo {exemplo.descricao!r}: tipo deve ser certo ou errado")
            if not exemplo.descricao.strip() or len(exemplo.descricao) > 200:
                problems.append("exemplo: descrição obrigatória, até 200 caracteres")
            if not exemplo.conteudo.strip():
                problems.append(f"exemplo {exemplo.descricao!r}: conteúdo vazio")
        if problems:
            raise CatalogValidationError("; ".join(problems))

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.regra_id,
            "nome": self.nome,
            "categoria": self.categoria,
            "tipo": self.tipo,
            "alvo": list(self.alvo),
            "status": self.status,
            "versao": self.versao,
            "parametros": dict(self.parametros),
            "severidade": dict(self.severidade),
            "descricao": self.descricao,
            "remediacao": self.remediacao,
            "referencia": self.referencia,
            "exemplos": [{"tipo": e.tipo, "descricao": e.descricao, "conteudo": e.conteudo} for e in self.exemplos],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Rule":
        try:
            parametros = dict(data.get("parametros") or {})
            # Anexo A writes OBR-01's warnings as a top-level key; the catalog keeps it as a parameter.
            if "recomendacoes_aviso" in data:
                parametros.setdefault("recomendacoes_aviso", data["recomendacoes_aviso"])
            alvo = data.get("alvo") or []
            return cls(
                regra_id=str(data["id"]).strip(),
                nome=str(data["nome"]),
                categoria=str(data["categoria"]),
                tipo=str(data["tipo"]),
                alvo=[a.strip() for a in (alvo.split(",") if isinstance(alvo, str) else alvo) if a.strip()],
                descricao=str(data.get("descricao") or ""),
                remediacao=str(data.get("remediacao") or ""),
                referencia=data.get("referencia"),
                status=str(data["status"]),
                versao=int(data.get("versao") or 0),
                parametros=parametros,
                severidade={str(k): str(v) for k, v in (data.get("severidade") or {}).items()},
                exemplos=[
                    RuleExample(tipo=str(e["tipo"]), descricao=str(e["descricao"]), conteudo=str(e["conteudo"]))
                    for e in data.get("exemplos") or []
                ],
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise CatalogValidationError(f"regra mal formada ({data.get('id', '?') if isinstance(data, dict) else '?'}): {exc}") from exc

    def content_key(self) -> dict[str, Any]:
        """What makes two versions the same rule — everything but the version bookkeeping."""
        content = self.to_json()
        content.pop("versao")
        return content


@dataclass
class RuleHistoryEntry:
    historico_id: int
    regra_id: str
    versao: int
    regra: Rule
    motivo: str
    alterado_por: str
    alterado_em: datetime | None


# --- Checkers ----------------------------------------------------------------------------------

@dataclass
class AnalyzedFile:
    """One file of the change (E3). `conteudo` is the PR version. A checker that works per element
    reads `elementos` (each with its own situation) and `chamadas_novas`; `situacao` is the
    file-level summary (domain/diff_context.py:file_situation) for one that doesn't."""

    caminho: str
    conteudo: str
    situacao: str = "elemento_alterado"
    status: str = "M"  # git --name-status: A, M or R
    caminho_anterior: str | None = None
    linguagem: str | None = None  # sql, cs, vb; None for anything else
    conteudo_destino: str | None = None
    hunks: list[DiffHunk] = field(default_factory=list)
    elementos: list[CodeElement] = field(default_factory=list)
    chamadas_novas: list[NewCall] = field(default_factory=list)
    # The sidecar's parse of the PR version (procedures/membros/invocacoes), so a rule never
    # parses again. The syntax tree itself stays in the .NET process; what a rule needs from it
    # is added to the sidecar's answer (E4, E5).
    arvore: dict[str, Any] | None = None
    erros_parse: list[str] = field(default_factory=list)

    @property
    def linhas_adicionadas(self) -> list[int]:
        return [n for h in self.hunks for n in h.linhas_adicionadas]

    def elemento_na_linha(self, linha: int) -> CodeElement | None:
        return element_at(self.elementos, linha)


@dataclass
class AnalysisContext:
    """`ContextoAnalise` (E3, task 8). Ignored files (ConfiguracaoReview.ArquivosIgnorados) are
    never in `arquivos` — only named in `arquivos_ignorados`."""

    arquivos: list[AnalyzedFile] = field(default_factory=list)
    pr_id: str = ""
    arquivos_ignorados: list[str] = field(default_factory=list)
    arquivos_removidos: list[str] = field(default_factory=list)
    # Something that kept the analysis from being complete (sidecar unavailable, unreadable file).
    avisos: list[str] = field(default_factory=list)

    def elementos(self, situacao: str | None = None) -> list[CodeElement]:
        return [e for a in self.arquivos for e in a.elementos if situacao is None or e.situacao == situacao]

    def arquivo(self, caminho: str) -> AnalyzedFile | None:
        return next((a for a in self.arquivos if a.caminho == caminho), None)


@dataclass(frozen=True)
class RuleFinding:
    """What a checker reports: where, and in which situation. The severity is not the checker's
    call — it comes from the catalog (RegraSeveridade) for that situation."""

    arquivo: str
    mensagem: str
    situacao: str = "elemento_alterado"
    linha: int | None = None
    elemento: str | None = None


@dataclass(frozen=True)
class CatalogFinding:
    regra_id: str
    regra_versao: int
    severidade: str
    arquivo: str
    mensagem: str
    situacao: str
    linha: int | None = None
    elemento: str | None = None


class RuleChecker(Protocol):
    """Anexo A's IVerificadorRegra: detection for one RegraId. `config` is the rule version in
    force, so parameters (OBR-02's itens_proibidos, SQL-PROC-001's nome_parametro) come from the
    catalog, never from code."""

    regra_id: str

    def verificar(self, contexto: AnalysisContext, config: Rule) -> list[RuleFinding]: ...


@dataclass
class ExampleResult:
    tipo: str
    descricao: str
    passou: bool
    detalhe: str = ""


@dataclass
class ValidationResult:
    """Fluxo 3, step 2: the rule's examples run against its checker. `verificado` is False when
    no checker is registered for the rule yet (E4/E5/E14 register them) — nothing could run."""

    verificado: bool
    exemplos: list[ExampleResult] = field(default_factory=list)
    mensagem: str = ""

    @property
    def aprovada(self) -> bool:
        return all(e.passou for e in self.exemplos)
