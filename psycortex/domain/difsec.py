"""Domain entities for the DifSec plan's own bookkeeping (docs/PLANO-DIFSEC.md) — review
baseline and golden set (E1). Plain dataclasses, same convention as domain/entities.py; the
`difsec` schema tables they map to are in infrastructure/db/difsec_models.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal


@dataclass
class AgentExecutionRecord:
    """One LLM call made during a review (difsec.ExecucaoAgente). `tokens_entrada` counts every
    input token the provider billed for the call — plain input plus cache writes and cache reads —
    because that's what the context-size reduction of E7 has to be measured against."""

    agente: str
    modelo: str
    tokens_entrada: int
    tokens_saida: int
    duracao_ms: int


@dataclass
class ReviewExecutionRecord:
    """One code review of one demand (difsec.ExecucaoReview)."""

    demanda_id: int
    pr_id: str
    commit_hash: str
    decisao: str
    duracao_ms: int
    iniciado_em: datetime
    agentes: list[AgentExecutionRecord] = field(default_factory=list)
    # Not judged by today's pipeline at all — triage by risk only arrives with E8.
    nivel_risco: str | None = None
    sla_estourado: bool = False
    execucao_id: int | None = None
    # Whether the PR stopped for a human instead of completing on its own — what "PR bloqueado"
    # means for the baseline. Derived on read, never stored: difsec.ExecucaoReview has no column
    # for it (see application/review_baseline_service.py:compute_baseline).
    bloqueado: bool | None = None
    # E6: the human's decision in PsyCortex (APROVADA / REPROVADA); None while nobody decided.
    # `decisao` above is, from E6 on, only the technical recommendation of the rules.
    decisao_humana: str | None = None
    decidido_por: str | None = None
    decidido_em: datetime | None = None


@dataclass
class AzureAction:
    """E6: one action DifSec takes on Azure DevOps for a human decision (difsec.AcaoAzure)."""

    demanda_id: int
    pr_id: str
    tipo: str
    chave: str
    estado: str
    tentativas: int = 0
    commit_hash: str | None = None
    detalhe: str | None = None
    criada_em: datetime | None = None
    atualizada_em: datetime | None = None


@dataclass
class GoldenExpected:
    """An expected finding of a golden-set case (difsec.GoldenSetEsperado). `regra_id` is None
    when only an AI reviewer could find it; `linha` is None when the whole file counts."""

    arquivo: str
    descricao: str
    regra_id: str | None = None
    linha: int | None = None
    esperado_id: int | None = None


@dataclass
class GoldenCase:
    """A past PR with a known problem (difsec.GoldenSetCaso)."""

    pr_origem_id: str
    commit_base: str
    commit_head: str
    categoria: str
    descricao: str
    esperados: list[GoldenExpected] = field(default_factory=list)
    caso_id: int | None = None


@dataclass(frozen=True)
class ReportedFinding:
    """A finding a review reported, in the shape golden-set matching needs. `origem` is 'regra'
    (a deterministic check) or 'ia'."""

    origem: str
    arquivo: str
    descricao: str
    regra_id: str | None = None
    linha: int | None = None


@dataclass
class GoldenCaseResult:
    caso_id: int
    modo: str
    esperados: int
    esperados_encontrados: int
    reportados: int
    reportados_corretos: int
    achados: list[ReportedFinding] = field(default_factory=list)
    execucao_id: int | None = None
    erro: str | None = None


@dataclass
class GoldenRunSummary:
    golden_execucao_id: int | None
    versao_difsec: str
    modo: str
    recall: Decimal
    precisao: Decimal
    resultados: list[GoldenCaseResult] = field(default_factory=list)
