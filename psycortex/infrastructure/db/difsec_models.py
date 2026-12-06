"""ORM models for the `difsec` catalog schema (docs/PLANO-DIFSEC.md, Anexo B) — table and column
names follow the plan's PascalCase spec exactly, unlike models.py's snake_case Portuguese names,
because the plan's own SQL (and every later etapa that queries these tables) is written against
them.

Deliberately on their own DeclarativeBase, not models.Base: everything here lives in the
`difsec` schema, which SQLite (the test suites' throwaway DB) has no notion of. Keeping it off
models.Base means every existing `Base.metadata.create_all(sqlite_engine)` keeps working
untouched; tests that need these tables create them through
`engine.execution_options(schema_translate_map={"difsec": None})` instead.

E1 adds the five baseline/golden-set tables; E2 adds the rule catalog (Regra and its child tables,
Supressao, Achado, CacheHunk, ConfiguracaoReview) exactly as Anexo B specifies. E1 also adds two
things the Anexo B script doesn't have:
- ExecucaoReview.DemandaId — which demand (this system's unit of review) the row describes, so
  recording is idempotent (re-recording a demand replaces its row, never duplicates it) and a
  backfill can tell which history it already covered.
- GoldenSetResultado (whole table) — per-case result of a `difsec golden run`. Anexo B only keeps
  the aggregate recall/precision, which can't show that two runs produced the *same* result
  (E1 acceptance criterion), only the same averages. Approved by the tech lead on 2026-10-22.

E6 (decided by the tech lead on 2026-10-24: the decision on a PR is always a human's) adds:
- ExecucaoReview.DecisaoHumana/DecididoPor/DecididoEm — the human's decision in PsyCortex, next to
  Decisao, which from E6 on is the technical recommendation the rules and the AI give the
  reviewer (application/review_outcome_service.py), never an approval or a rejection by itself.
- AcaoAzure (whole table) — one row per action DifSec takes on Azure DevOps on behalf of a human
  decision, keyed so a retry or a duplicate request never repeats one that already happened.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Integer, Numeric, String, Text, Unicode, UnicodeText,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA = "difsec"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class DifSecBase(DeclarativeBase):
    pass


DECISOES = ("REPROVADA", "APROVADA COM COMENTARIOS", "APROVADA")
DECISOES_HUMANAS = ("APROVADA", "REPROVADA")


class ExecucaoReviewModel(DifSecBase):
    __tablename__ = "ExecucaoReview"
    __table_args__ = (
        CheckConstraint("NivelRisco IN ('baixo','medio','alto')", name="CK_ExecucaoReview_NivelRisco"),
        CheckConstraint(
            "Decisao IN ('REPROVADA','APROVADA COM COMENTARIOS','APROVADA')", name="CK_ExecucaoReview_Decisao"
        ),
        {"schema": SCHEMA},
    )

    execucao_id: Mapped[int] = mapped_column(
        "ExecucaoId", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    pr_id: Mapped[str] = mapped_column("PrId", String(50))
    commit_hash: Mapped[str] = mapped_column("CommitHash", String(40))
    nivel_risco: Mapped[str | None] = mapped_column("NivelRisco", String(10), nullable=True)
    decisao: Mapped[str] = mapped_column("Decisao", String(30))
    sla_estourado: Mapped[bool] = mapped_column("SlaEstourado", Boolean, default=False)
    duracao_ms: Mapped[int] = mapped_column("DuracaoMs", Integer)
    iniciado_em: Mapped[datetime] = mapped_column("IniciadoEm", DateTime, default=_utcnow)
    demanda_id: Mapped[int | None] = mapped_column("DemandaId", Integer, nullable=True, index=True)
    decisao_humana: Mapped[str | None] = mapped_column("DecisaoHumana", String(30), nullable=True)
    decidido_por: Mapped[str | None] = mapped_column("DecididoPor", Unicode(100), nullable=True)
    decidido_em: Mapped[datetime | None] = mapped_column("DecididoEm", DateTime, nullable=True)


class ExecucaoAgenteModel(DifSecBase):
    __tablename__ = "ExecucaoAgente"
    __table_args__ = {"schema": SCHEMA}

    execucao_agente_id: Mapped[int] = mapped_column(
        "ExecucaoAgenteId", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    execucao_id: Mapped[int] = mapped_column(
        "ExecucaoId", BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey(f"{SCHEMA}.ExecucaoReview.ExecucaoId"), index=True,
    )
    agente: Mapped[str] = mapped_column("Agente", String(100))
    modelo: Mapped[str] = mapped_column("Modelo", String(100))
    tokens_entrada: Mapped[int] = mapped_column("TokensEntrada", Integer)
    tokens_saida: Mapped[int] = mapped_column("TokensSaida", Integer)
    duracao_ms: Mapped[int] = mapped_column("DuracaoMs", Integer)


class GoldenSetCasoModel(DifSecBase):
    __tablename__ = "GoldenSetCaso"
    __table_args__ = {"schema": SCHEMA}

    caso_id: Mapped[int] = mapped_column("CasoId", Integer, primary_key=True, autoincrement=True)
    pr_origem_id: Mapped[str] = mapped_column("PrOrigemId", String(50))
    commit_base: Mapped[str] = mapped_column("CommitBase", String(40))
    commit_head: Mapped[str] = mapped_column("CommitHead", String(40))
    categoria: Mapped[str] = mapped_column("Categoria", String(50))
    descricao: Mapped[str] = mapped_column("Descricao", String(400))


class GoldenSetEsperadoModel(DifSecBase):
    __tablename__ = "GoldenSetEsperado"
    __table_args__ = {"schema": SCHEMA}

    esperado_id: Mapped[int] = mapped_column("EsperadoId", Integer, primary_key=True, autoincrement=True)
    caso_id: Mapped[int] = mapped_column("CasoId", Integer, ForeignKey(f"{SCHEMA}.GoldenSetCaso.CasoId"), index=True)
    # NULL when the expected finding is one only an AI reviewer could make (no catalog rule).
    regra_id: Mapped[str | None] = mapped_column("RegraId", String(30), nullable=True)
    arquivo: Mapped[str] = mapped_column("Arquivo", String(400))
    linha: Mapped[int | None] = mapped_column("Linha", Integer, nullable=True)
    descricao: Mapped[str] = mapped_column("Descricao", String(400))


class GoldenSetExecucaoModel(DifSecBase):
    __tablename__ = "GoldenSetExecucao"
    __table_args__ = {"schema": SCHEMA}

    golden_execucao_id: Mapped[int] = mapped_column("GoldenExecucaoId", Integer, primary_key=True, autoincrement=True)
    versao_difsec: Mapped[str] = mapped_column("VersaoDifSec", String(50))
    recall: Mapped[Decimal] = mapped_column("Recall", Numeric(5, 4))
    precisao: Mapped[Decimal] = mapped_column("Precisao", Numeric(5, 4))
    executado_em: Mapped[datetime] = mapped_column("ExecutadoEm", DateTime, default=_utcnow)


class GoldenSetResultadoModel(DifSecBase):
    __tablename__ = "GoldenSetResultado"
    __table_args__ = {"schema": SCHEMA}

    resultado_id: Mapped[int] = mapped_column("ResultadoId", Integer, primary_key=True, autoincrement=True)
    golden_execucao_id: Mapped[int] = mapped_column(
        "GoldenExecucaoId", Integer, ForeignKey(f"{SCHEMA}.GoldenSetExecucao.GoldenExecucaoId"), index=True
    )
    caso_id: Mapped[int] = mapped_column("CasoId", Integer, ForeignKey(f"{SCHEMA}.GoldenSetCaso.CasoId"))
    # 'deterministico' (catalog rules / analyzers only, no AI) or 'completo' (full AI review too).
    modo: Mapped[str] = mapped_column("Modo", String(20))
    esperados: Mapped[int] = mapped_column("Esperados", Integer)
    esperados_encontrados: Mapped[int] = mapped_column("EsperadosEncontrados", Integer)
    reportados: Mapped[int] = mapped_column("Reportados", Integer)
    reportados_corretos: Mapped[int] = mapped_column("ReportadosCorretos", Integer)
    # Sorted, canonical list of findings reported — what makes two runs comparable item by item.
    achados_json: Mapped[str] = mapped_column("AchadosJson", Text)
    # The review this case produced in 'completo' mode, so the baseline can exclude golden runs.
    execucao_id: Mapped[int | None] = mapped_column(
        "ExecucaoId", BigInteger().with_variant(Integer, "sqlite"), nullable=True
    )
    erro: Mapped[str | None] = mapped_column("Erro", Text, nullable=True)


# --- E2: rule catalog --------------------------------------------------------------------------

class RegraModel(DifSecBase):
    __tablename__ = "Regra"
    __table_args__ = (
        CheckConstraint("Tipo IN ('obrigatoria','convencao')", name="CK_Regra_Tipo"),
        CheckConstraint("Status IN ('rascunho','aviso','ativa','inativa')", name="CK_Regra_Status"),
        {"schema": SCHEMA},
    )

    regra_id: Mapped[str] = mapped_column("RegraId", String(30), primary_key=True)
    nome: Mapped[str] = mapped_column("Nome", Unicode(200))
    categoria: Mapped[str] = mapped_column("Categoria", String(50))
    tipo: Mapped[str] = mapped_column("Tipo", String(20))
    alvo: Mapped[str] = mapped_column("Alvo", String(100))
    descricao: Mapped[str] = mapped_column("Descricao", UnicodeText)
    remediacao: Mapped[str] = mapped_column("Remediacao", UnicodeText)
    referencia: Mapped[str | None] = mapped_column("Referencia", Unicode(400), nullable=True)
    status: Mapped[str] = mapped_column("Status", String(20))
    versao: Mapped[int] = mapped_column("Versao", Integer)
    atualizado_em: Mapped[datetime] = mapped_column("AtualizadoEm", DateTime, default=_utcnow)
    atualizado_por: Mapped[str] = mapped_column("AtualizadoPor", Unicode(100))


class RegraParametroModel(DifSecBase):
    __tablename__ = "RegraParametro"
    __table_args__ = {"schema": SCHEMA}

    regra_id: Mapped[str] = mapped_column("RegraId", String(30), ForeignKey(f"{SCHEMA}.Regra.RegraId"), primary_key=True)
    chave: Mapped[str] = mapped_column("Chave", String(100), primary_key=True)
    # JSON when the value is a list or a map; the plain text otherwise (Anexo B).
    valor: Mapped[str] = mapped_column("Valor", UnicodeText)


class RegraSeveridadeModel(DifSecBase):
    __tablename__ = "RegraSeveridade"
    __table_args__ = (
        CheckConstraint(
            "Severidade IN ('bloqueante','exige_correcao','aviso','divida','ignorar')", name="CK_RegraSeveridade_Severidade"
        ),
        {"schema": SCHEMA},
    )

    regra_id: Mapped[str] = mapped_column("RegraId", String(30), ForeignKey(f"{SCHEMA}.Regra.RegraId"), primary_key=True)
    situacao: Mapped[str] = mapped_column("Situacao", String(40), primary_key=True)
    severidade: Mapped[str] = mapped_column("Severidade", String(20))


class RegraExemploModel(DifSecBase):
    __tablename__ = "RegraExemplo"
    __table_args__ = (CheckConstraint("Tipo IN ('certo','errado')", name="CK_RegraExemplo_Tipo"), {"schema": SCHEMA})

    exemplo_id: Mapped[int] = mapped_column("ExemploId", Integer, primary_key=True, autoincrement=True)
    regra_id: Mapped[str] = mapped_column("RegraId", String(30), ForeignKey(f"{SCHEMA}.Regra.RegraId"), index=True)
    tipo: Mapped[str] = mapped_column("Tipo", String(10))
    descricao: Mapped[str] = mapped_column("Descricao", Unicode(200))
    conteudo: Mapped[str] = mapped_column("Conteudo", UnicodeText)


class RegraHistoricoModel(DifSecBase):
    __tablename__ = "RegraHistorico"
    __table_args__ = {"schema": SCHEMA}

    historico_id: Mapped[int] = mapped_column("HistoricoId", Integer, primary_key=True, autoincrement=True)
    regra_id: Mapped[str] = mapped_column("RegraId", String(30), index=True)
    versao: Mapped[int] = mapped_column("Versao", Integer)
    # The whole rule (Rule.to_json) as it was in that version.
    conteudo_json: Mapped[str] = mapped_column("ConteudoJson", UnicodeText)
    motivo: Mapped[str] = mapped_column("Motivo", Unicode(400))
    alterado_por: Mapped[str] = mapped_column("AlteradoPor", Unicode(100))
    alterado_em: Mapped[datetime] = mapped_column("AlteradoEm", DateTime, default=_utcnow)


class SupressaoModel(DifSecBase):
    __tablename__ = "Supressao"
    __table_args__ = {"schema": SCHEMA}

    supressao_id: Mapped[int] = mapped_column("SupressaoId", Integer, primary_key=True, autoincrement=True)
    regra_id: Mapped[str] = mapped_column("RegraId", String(30), ForeignKey(f"{SCHEMA}.Regra.RegraId"))
    arquivo: Mapped[str] = mapped_column("Arquivo", Unicode(400))
    elemento: Mapped[str] = mapped_column("Elemento", Unicode(256))
    motivo: Mapped[str] = mapped_column("Motivo", Unicode(400))
    pr_id: Mapped[str] = mapped_column("PrId", String(50))
    aprovado_por: Mapped[str | None] = mapped_column("AprovadoPor", Unicode(100), nullable=True)
    aprovado_em: Mapped[datetime | None] = mapped_column("AprovadoEm", DateTime, nullable=True)
    ativa: Mapped[bool] = mapped_column("Ativa", Boolean, default=True)
    criada_em: Mapped[datetime] = mapped_column("CriadaEm", DateTime, default=_utcnow)


class AchadoModel(DifSecBase):
    __tablename__ = "Achado"
    __table_args__ = (CheckConstraint("Origem IN ('regra','ia')", name="CK_Achado_Origem"), {"schema": SCHEMA})

    achado_id: Mapped[int] = mapped_column(
        "AchadoId", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    execucao_id: Mapped[int | None] = mapped_column(
        "ExecucaoId", BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey(f"{SCHEMA}.ExecucaoReview.ExecucaoId"), nullable=True, index=True,
    )
    pr_id: Mapped[str] = mapped_column("PrId", String(50))
    regra_id: Mapped[str | None] = mapped_column("RegraId", String(30), nullable=True)
    regra_versao: Mapped[int | None] = mapped_column("RegraVersao", Integer, nullable=True)
    origem: Mapped[str] = mapped_column("Origem", String(10))
    arquivo: Mapped[str] = mapped_column("Arquivo", Unicode(400))
    linha: Mapped[int | None] = mapped_column("Linha", Integer, nullable=True)
    elemento: Mapped[str | None] = mapped_column("Elemento", Unicode(256), nullable=True)
    situacao: Mapped[str | None] = mapped_column("Situacao", String(40), nullable=True)
    severidade: Mapped[str] = mapped_column("Severidade", String(20))
    mensagem: Mapped[str] = mapped_column("Mensagem", UnicodeText)
    util: Mapped[bool | None] = mapped_column("Util", Boolean, nullable=True)
    criado_em: Mapped[datetime] = mapped_column("CriadoEm", DateTime, default=_utcnow)


class CacheHunkModel(DifSecBase):
    __tablename__ = "CacheHunk"
    __table_args__ = {"schema": SCHEMA}

    pr_id: Mapped[str] = mapped_column("PrId", String(50), primary_key=True)
    hash_hunk: Mapped[str] = mapped_column("HashHunk", String(64), primary_key=True)
    arquivo: Mapped[str] = mapped_column("Arquivo", Unicode(400))
    revisado_em: Mapped[datetime] = mapped_column("RevisadoEm", DateTime, default=_utcnow)


class ConfiguracaoReviewModel(DifSecBase):
    __tablename__ = "ConfiguracaoReview"
    __table_args__ = {"schema": SCHEMA}

    chave: Mapped[str] = mapped_column("Chave", String(100), primary_key=True)
    valor: Mapped[str] = mapped_column("Valor", UnicodeText)


ESTADOS_ACAO_AZURE = ("pendente", "em_andamento", "concluida", "falhou", "bloqueada")


class AcaoAzureModel(DifSecBase):
    """E6: what DifSec did (or still has to do) on Azure DevOps for a human decision. `Chave` is
    the idempotency key (demand, committee round, action, target): the unique index is what keeps
    a double click, a retry or two workers from doing the same thing twice."""

    __tablename__ = "AcaoAzure"
    __table_args__ = (
        CheckConstraint(
            "Estado IN ('pendente','em_andamento','concluida','falhou','bloqueada')", name="CK_AcaoAzure_Estado"
        ),
        {"schema": SCHEMA},
    )

    acao_id: Mapped[int] = mapped_column(
        "AcaoId", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    demanda_id: Mapped[int] = mapped_column("DemandaId", Integer, index=True)
    pr_id: Mapped[str] = mapped_column("PrId", String(50))
    tipo: Mapped[str] = mapped_column("Tipo", String(40))
    chave: Mapped[str] = mapped_column("Chave", String(200), unique=True)
    estado: Mapped[str] = mapped_column("Estado", String(20))
    tentativas: Mapped[int] = mapped_column("Tentativas", Integer, default=0)
    commit_hash: Mapped[str | None] = mapped_column("CommitHash", String(40), nullable=True)
    detalhe: Mapped[str | None] = mapped_column("Detalhe", UnicodeText, nullable=True)
    criada_em: Mapped[datetime] = mapped_column("CriadaEm", DateTime, default=_utcnow)
    atualizada_em: Mapped[datetime] = mapped_column("AtualizadaEm", DateTime, default=_utcnow)


ESTADOS_FILA_PR = ("pendente", "em_andamento", "concluida", "falhou", "ignorada", "encerrada")


class FilaRevisaoPrModel(DifSecBase):
    """E6 polling: one row per team PR and source commit found on Azure DevOps. `Chave`
    (organization/project/repository/PR@commit) is unique: a commit is reviewed once, a new
    commit is a new row. `PossuidoAte` is the lease of whoever is reviewing it right now."""

    __tablename__ = "FilaRevisaoPr"
    __table_args__ = (
        CheckConstraint(
            "Estado IN ('pendente','em_andamento','concluida','falhou','ignorada','encerrada')", name="CK_FilaRevisaoPr_Estado"
        ),
        {"schema": SCHEMA},
    )

    fila_id: Mapped[int] = mapped_column(
        "FilaId", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    chave: Mapped[str] = mapped_column("Chave", String(400), unique=True)
    projeto_slug: Mapped[str] = mapped_column("ProjetoSlug", String(100))
    organizacao: Mapped[str] = mapped_column("Organizacao", Unicode(200))
    projeto_azure: Mapped[str] = mapped_column("ProjetoAzure", Unicode(200))
    repositorio_id: Mapped[str] = mapped_column("RepositorioId", String(64))
    pr_numero: Mapped[int] = mapped_column("PrNumero", Integer, index=True)
    commit_hash: Mapped[str] = mapped_column("CommitHash", String(40))
    branch_origem: Mapped[str] = mapped_column("BranchOrigem", Unicode(400))
    branch_destino: Mapped[str] = mapped_column("BranchDestino", Unicode(400))
    criador: Mapped[str] = mapped_column("Criador", Unicode(256))
    criador_id: Mapped[str | None] = mapped_column("CriadorId", String(64), nullable=True)
    estado: Mapped[str] = mapped_column("Estado", String(20))
    tentativas: Mapped[int] = mapped_column("Tentativas", Integer, default=0)
    demanda_id: Mapped[int | None] = mapped_column("DemandaId", Integer, nullable=True)
    detalhe: Mapped[str | None] = mapped_column("Detalhe", UnicodeText, nullable=True)
    possuido_ate: Mapped[datetime | None] = mapped_column("PossuidoAte", DateTime, nullable=True)
    push_em: Mapped[datetime | None] = mapped_column("PushEm", DateTime, nullable=True)
    criado_em: Mapped[datetime] = mapped_column("CriadoEm", DateTime, default=_utcnow)
    atualizado_em: Mapped[datetime] = mapped_column("AtualizadoEm", DateTime, default=_utcnow)


class CicloPollingPrModel(DifSecBase):
    """E6 polling: one row per cycle — the log of the last runs."""

    __tablename__ = "CicloPollingPr"
    __table_args__ = {"schema": SCHEMA}

    ciclo_id: Mapped[int] = mapped_column(
        "CicloId", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    iniciado_em: Mapped[datetime] = mapped_column("IniciadoEm", DateTime, default=_utcnow)
    finalizado_em: Mapped[datetime | None] = mapped_column("FinalizadoEm", DateTime, nullable=True)
    encontradas: Mapped[int] = mapped_column("Encontradas", Integer, default=0)
    elegiveis: Mapped[int] = mapped_column("Elegiveis", Integer, default=0)
    processadas: Mapped[int] = mapped_column("Processadas", Integer, default=0)
    ignoradas: Mapped[int] = mapped_column("Ignoradas", Integer, default=0)
    falhas: Mapped[int] = mapped_column("Falhas", Integer, default=0)
    aguardando: Mapped[int] = mapped_column("Aguardando", Integer, default=0)
    detalhe: Mapped[str | None] = mapped_column("Detalhe", UnicodeText, nullable=True)
