"""SQLAlchemy ORM models — one per domain entity in domain/entities.py.

These mirror the domain dataclasses field-for-field; repositories.py is the only place that
translates between the two. Keeping ORM models out of domain/ and application/ is what makes
the persistence layer replaceable.

Table/column names are in Portuguese at the DB level (user decision, 2026-09-12: everything a
DBA/auditor sees directly in the schema should read in Portuguese) via `__tablename__` and each
`mapped_column(name=...)` — the Python attribute names, and therefore every other file in this
codebase (repositories.py, entities.py, tests, ...), are deliberately untouched. See
`psycortex/infrastructure/db/migrations/versions/` for the rename migration and
`docs/decisions/` for anything that needed a real decision rather than a mechanical rename.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from psycortex.infrastructure.db.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ProjectModel(Base):
    __tablename__ = "projetos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    name: Mapped[str] = mapped_column("nome", String(255))
    docgen_config: Mapped[dict] = mapped_column("configuracao_docgen", JSON, default=dict)
    repository_path: Mapped[str | None] = mapped_column("caminho_repositorio", String(1000), nullable=True)
    github_repo: Mapped[str | None] = mapped_column("repositorio_github", String(255), nullable=True)
    # Modo Mentor: nullable, defaults to falsy for every pre-existing row — see
    # domain/entities.py:Project.mentor_review_mode_enabled for the off-by-default contract.
    mentor_review_mode_enabled: Mapped[bool | None] = mapped_column(
        "modo_revisao_mentor_habilitado", Boolean, nullable=True, default=False
    )
    git_diff_trigger_mode: Mapped[str] = mapped_column(
        "modo_gatilho_revisao_git", String(20), default="manual", server_default="manual"
    )
    deployment_profile: Mapped[dict] = mapped_column("perfil_implantacao", JSON, default=dict)
    # See domain/entities.py:Project.specialist_concurrency.
    specialist_concurrency: Mapped[int] = mapped_column(
        "concorrencia_especialistas", Integer, default=2, server_default="2"
    )
    created_at: Mapped[datetime] = mapped_column("criado_em", DateTime, default=_utcnow)

    specialists: Mapped[list["SpecialistDefinitionModel"]] = relationship(back_populates="project")
    demands: Mapped[list["DemandModel"]] = relationship(back_populates="project")


class SpecialistDefinitionModel(Base):
    __tablename__ = "definicoes_especialistas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column("projeto_id", ForeignKey("projetos.id"), index=True)
    key: Mapped[str] = mapped_column("chave", String(100), index=True)
    role: Mapped[str] = mapped_column("papel", String(255))
    system_prompt_body: Mapped[str] = mapped_column("corpo_prompt_sistema", Text)
    trigger_keywords: Mapped[list] = mapped_column("palavras_chave_gatilho", JSON, default=list)
    trigger_demand_types: Mapped[list] = mapped_column("tipos_demanda_gatilho", JSON, default=list)
    reference_docs: Mapped[list] = mapped_column("documentos_referencia", JSON, default=list)
    is_committee_eligible: Mapped[bool] = mapped_column("elegivel_comite", Boolean, default=True)
    always_include_in_committee_for: Mapped[list] = mapped_column(
        "sempre_incluir_comite_para", JSON, default=list
    )
    model_override: Mapped[str | None] = mapped_column("sobrescrita_modelo", String(100), nullable=True)
    # AI cost-orchestration Etapa C (ADR-0019)
    model_tier: Mapped[str] = mapped_column("nivel_modelo", String(20), default="standard", server_default="standard")
    version: Mapped[int] = mapped_column("versao", Integer, default=1)
    active: Mapped[bool] = mapped_column("ativo", Boolean, default=True)

    project: Mapped["ProjectModel"] = relationship(back_populates="specialists")


class DemandModel(Base):
    __tablename__ = "demandas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column("projeto_id", ForeignKey("projetos.id"), index=True)
    title: Mapped[str] = mapped_column("titulo", String(500))
    description: Mapped[str] = mapped_column("descricao", Text)
    submitted_by: Mapped[str | None] = mapped_column("submetido_por", String(255), nullable=True)
    # Per-demand override of whether the pipeline consults the configured repository at all —
    # see domain/entities.py:Demand.consult_repository for the full rationale.
    consult_repository: Mapped[bool] = mapped_column("consultar_repositorio", Boolean, default=True, server_default="1")
    # See domain/entities.py:Demand.submitted_by_level for the rationale.
    submitted_by_level: Mapped[str | None] = mapped_column("nivel_submissor", String(50), nullable=True)
    status: Mapped[str] = mapped_column(String(50), default="pending")
    created_at: Mapped[datetime] = mapped_column("criado_em", DateTime, default=_utcnow)
    completed_at: Mapped[datetime | None] = mapped_column("concluido_em", DateTime, nullable=True)
    # See domain/entities.py:Demand.origin_demand_id / analyzed_commit.
    origin_demand_id: Mapped[int | None] = mapped_column("demanda_origem_id", ForeignKey("demandas.id"), nullable=True, index=True)
    analyzed_commit: Mapped[str | None] = mapped_column("commit_analisado", String(64), nullable=True)
    # See domain/entities.py:Demand.base_commit.
    base_commit: Mapped[str | None] = mapped_column("commit_base", String(64), nullable=True)
    # See domain/entities.py:Demand.origin_context.
    origin_context: Mapped[str | None] = mapped_column("contexto_origem", Text, nullable=True)
    # See domain/entities.py:Demand.business_notes.
    business_notes: Mapped[str | None] = mapped_column("observacoes_negocio", Text, nullable=True)
    # See domain/entities.py:Demand.external_reference / external_reference_key.
    external_reference: Mapped[dict | None] = mapped_column("referencia_externa", JSON, nullable=True)
    external_reference_key: Mapped[str | None] = mapped_column(
        "chave_referencia_externa", String(300), nullable=True, index=True
    )
    # See domain/entities.py:Demand.evidence_post_error.
    evidence_post_error: Mapped[str | None] = mapped_column("erro_postagem_evidencia", Text, nullable=True)

    project: Mapped["ProjectModel"] = relationship(back_populates="demands")


class PipelineRunModel(Base):
    __tablename__ = "execucoes_pipeline"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    demand_id: Mapped[int] = mapped_column("demanda_id", ForeignKey("demandas.id"), unique=True, index=True)
    started_at: Mapped[datetime] = mapped_column("iniciado_em", DateTime, default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column("finalizado_em", DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(50), default="pending")

    stages: Mapped[list["PipelineStageModel"]] = relationship(back_populates="pipeline_run")


class PipelineStageModel(Base):
    __tablename__ = "etapas_pipeline"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pipeline_run_id: Mapped[int] = mapped_column(
        "execucao_pipeline_id", ForeignKey("execucoes_pipeline.id"), index=True
    )
    stage_type: Mapped[str] = mapped_column("tipo_etapa", String(50))
    round_number: Mapped[int] = mapped_column("numero_rodada", Integer, default=1)
    status: Mapped[str] = mapped_column(String(50), default="pending")
    started_at: Mapped[datetime] = mapped_column("iniciado_em", DateTime, default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column("finalizado_em", DateTime, nullable=True)
    input_json: Mapped[dict] = mapped_column("entrada_json", JSON, default=dict)
    output_json: Mapped[dict] = mapped_column("saida_json", JSON, default=dict)
    error: Mapped[str | None] = mapped_column("erro", Text, nullable=True)

    pipeline_run: Mapped["PipelineRunModel"] = relationship(back_populates="stages")
    executions: Mapped[list["SpecialistExecutionModel"]] = relationship(back_populates="pipeline_stage")


class AuditRunModel(Base):
    """Módulo 09 (Auditor, ADR-0011): a proactive, whole-repository scan — not tied to a demand's
    pipeline. `specialist_executions.audit_run_id` (below) points here for audit-triggered LLM
    calls, alongside the existing `pipeline_stage_id` FK for demand-triggered ones."""

    __tablename__ = "execucoes_auditoria"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column("projeto_id", ForeignKey("projetos.id"), index=True)
    status: Mapped[str] = mapped_column(String(50), default="pending")
    started_at: Mapped[datetime] = mapped_column("iniciado_em", DateTime, default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column("finalizado_em", DateTime, nullable=True)
    error: Mapped[str | None] = mapped_column("erro", Text, nullable=True)


class AuditFindingModel(Base):
    __tablename__ = "achados_auditoria"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    audit_run_id: Mapped[int] = mapped_column(
        "execucao_auditoria_id", ForeignKey("execucoes_auditoria.id"), index=True
    )
    specialist_key: Mapped[str] = mapped_column("chave_especialista", String(100))
    severity: Mapped[str] = mapped_column("severidade", String(20), index=True)
    category: Mapped[str] = mapped_column("categoria", String(50))
    location: Mapped[str] = mapped_column("localizacao", String(500))
    description: Mapped[str] = mapped_column("descricao", Text)
    recommendation: Mapped[str] = mapped_column("recomendacao", Text)
    confidence: Mapped[float | None] = mapped_column("confianca", Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column("criado_em", DateTime, default=_utcnow)


class SecretScanRunModel(Base):
    """Módulo Scanner de Segredos: an on-demand, whole-repository, non-LLM sweep — the free,
    instant counterpart to AuditRunModel above. No specialist_executions FK here, since no LLM
    call is ever made for this module."""

    __tablename__ = "execucoes_scanner_segredos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column("projeto_id", ForeignKey("projetos.id"), index=True)
    status: Mapped[str] = mapped_column(String(50), default="pending")
    files_scanned: Mapped[int] = mapped_column("arquivos_verificados", Integer, default=0)
    findings_count: Mapped[int] = mapped_column("total_achados", Integer, default=0)
    started_at: Mapped[datetime] = mapped_column("iniciado_em", DateTime, default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column("finalizado_em", DateTime, nullable=True)
    error: Mapped[str | None] = mapped_column("erro", Text, nullable=True)


class SecretScanFindingModel(Base):
    """Never a column for the matched value itself — secret_scanner.py's find_secrets_in_text
    only ever returns a pattern name and a line number, so there is nothing else to store."""

    __tablename__ = "achados_scanner_segredos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scan_run_id: Mapped[int] = mapped_column(
        "execucao_scanner_id", ForeignKey("execucoes_scanner_segredos.id"), index=True
    )
    file_path: Mapped[str] = mapped_column("caminho_arquivo", String(1000))
    line_number: Mapped[int] = mapped_column("numero_linha", Integer)
    pattern_name: Mapped[str] = mapped_column("nome_padrao", String(100))
    created_at: Mapped[datetime] = mapped_column("criado_em", DateTime, default=_utcnow)


class SpecialistExecutionModel(Base):
    __tablename__ = "execucoes_especialistas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Exactly one of pipeline_stage_id/audit_run_id is set per row — see the domain entity's own
    # docstring (domain/entities.py:SpecialistExecution) for the invariant. Both nullable rather
    # than a DB-level CHECK constraint, matching this codebase's existing style (no CHECK
    # constraints anywhere else either).
    pipeline_stage_id: Mapped[int | None] = mapped_column(
        "etapa_pipeline_id", ForeignKey("etapas_pipeline.id"), nullable=True, index=True
    )
    audit_run_id: Mapped[int | None] = mapped_column(
        "execucao_auditoria_id", ForeignKey("execucoes_auditoria.id"), nullable=True, index=True
    )
    specialist_id: Mapped[int | None] = mapped_column(
        "especialista_id", ForeignKey("definicoes_especialistas.id"), nullable=True
    )
    specialist_key_snapshot: Mapped[str] = mapped_column("chave_especialista_snapshot", String(100))
    specialist_role_snapshot: Mapped[str] = mapped_column("papel_especialista_snapshot", String(50), default="advisor")
    prompt_sent: Mapped[str] = mapped_column("prompt_enviado", Text)
    raw_output: Mapped[str] = mapped_column("saida_bruta", Text)
    model_used: Mapped[str] = mapped_column("modelo_usado", String(100))
    # AI cost-orchestration (ADR-0017): self-reported by CompletionResult.provider — None only for
    # rows persisted before this column existed.
    provider_used: Mapped[str | None] = mapped_column("provedor_usado", String(50), nullable=True)
    started_at: Mapped[datetime] = mapped_column("iniciado_em", DateTime, default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column("finalizado_em", DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(50), default="pending")
    usage_json: Mapped[dict] = mapped_column("uso_json", JSON, default=dict)
    error: Mapped[str | None] = mapped_column("erro", Text, nullable=True)
    # ADR-0009 (Auditor)
    confidence: Mapped[float | None] = mapped_column("confianca", Float, nullable=True)
    confidence_rationale: Mapped[str | None] = mapped_column("justificativa_confianca", Text, nullable=True)
    playbook_snapshot_hash: Mapped[str | None] = mapped_column(
        "hash_snapshot_playbook", String(64), nullable=True, index=True
    )
    # AI cost-orchestration Etapa E (ADR-0021)
    via_batch: Mapped[bool] = mapped_column("via_lote", Boolean, default=False, server_default="0")
    blocked: Mapped[bool] = mapped_column("bloqueado", Boolean, default=False, server_default="0")
    blocked_reason: Mapped[str | None] = mapped_column("motivo_bloqueio", Text, nullable=True)

    pipeline_stage: Mapped["PipelineStageModel"] = relationship(back_populates="executions")


class PlaybookSnapshotModel(Base):
    """ADR-0009 (Auditor): content-addressed, immutable — no update path is ever exposed by
    PlaybookSnapshotRepository, matching SpecialistExecution/CommitteeDecision's own create-only
    convention."""

    __tablename__ = "snapshots_playbook"
    __table_args__ = (UniqueConstraint("projeto_id", "hash_conteudo", name="uq_playbook_snapshot_project_hash"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column("projeto_id", ForeignKey("projetos.id"), index=True)
    content_hash: Mapped[str] = mapped_column("hash_conteudo", String(64), index=True)
    specialist_key: Mapped[str] = mapped_column("chave_especialista", String(100), index=True)
    playbook_ids: Mapped[list] = mapped_column("ids_playbooks", JSON, default=list)
    guidance_text: Mapped[str] = mapped_column("texto_orientacao", Text)
    first_seen_at: Mapped[datetime] = mapped_column("primeira_ocorrencia_em", DateTime, default=_utcnow)


class CommitteeDecisionModel(Base):
    __tablename__ = "decisoes_comite"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pipeline_run_id: Mapped[int] = mapped_column(
        "execucao_pipeline_id", ForeignKey("execucoes_pipeline.id"), index=True
    )
    round_number: Mapped[int] = mapped_column("numero_rodada", Integer, default=1)
    change_types: Mapped[list] = mapped_column("tipos_mudanca", JSON, default=list)
    participating_specialist_ids: Mapped[list] = mapped_column("ids_especialistas_participantes", JSON, default=list)
    individual_verdicts: Mapped[list] = mapped_column("veredictos_individuais", JSON, default=list)
    consolidated_verdict: Mapped[str] = mapped_column("veredicto_consolidado", String(50))
    summary: Mapped[str] = mapped_column("resumo", Text)
    approved_items: Mapped[list] = mapped_column("itens_aprovados", JSON, default=list)
    rejected_items: Mapped[list] = mapped_column("itens_rejeitados", JSON, default=list)
    risks: Mapped[list] = mapped_column("riscos", JSON, default=list)
    pending_items: Mapped[list] = mapped_column("itens_pendentes", JSON, default=list)
    recommendations: Mapped[list] = mapped_column("recomendacoes", JSON, default=list)
    created_at: Mapped[datetime] = mapped_column("criado_em", DateTime, default=_utcnow)
    # Human-approval override — see domain/entities.py:CommitteeDecision for the contract.
    approved_by: Mapped[str | None] = mapped_column("aprovado_por", String(255), nullable=True)
    approval_justification: Mapped[str | None] = mapped_column("justificativa_aprovacao", Text, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column("aprovado_em", DateTime, nullable=True)
    # Pause/reject — see domain/entities.py:CommitteeDecision for the contract.
    paused_by: Mapped[str | None] = mapped_column("pausado_por", String(255), nullable=True)
    paused_at: Mapped[datetime | None] = mapped_column("pausado_em", DateTime, nullable=True)
    rejected_by: Mapped[str | None] = mapped_column("reprovado_por", String(255), nullable=True)
    rejection_justification: Mapped[str | None] = mapped_column("justificativa_reprovacao", Text, nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column("reprovado_em", DateTime, nullable=True)


class ResearchedComponentModel(Base):
    __tablename__ = "componentes_pesquisados"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    demand_id: Mapped[int] = mapped_column("demanda_id", ForeignKey("demandas.id"), index=True)
    name: Mapped[str] = mapped_column("nome", String(255))
    kind: Mapped[str] = mapped_column("tipo", String(50))
    reason: Mapped[str] = mapped_column("motivo", Text)
    responsible_specialist_id: Mapped[int | None] = mapped_column(
        "especialista_responsavel_id", ForeignKey("definicoes_especialistas.id"), nullable=True
    )
    adopted_solution: Mapped[str] = mapped_column("solucao_adotada", Text)
    created_at: Mapped[datetime] = mapped_column("criado_em", DateTime, default=_utcnow)


class TechnicalDecisionModel(Base):
    __tablename__ = "decisoes_tecnicas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column("projeto_id", ForeignKey("projetos.id"), index=True)
    demand_id: Mapped[int] = mapped_column("demanda_id", ForeignKey("demandas.id"), index=True)
    scope: Mapped[str] = mapped_column("escopo", String(255))
    title: Mapped[str] = mapped_column("titulo", String(500))
    context: Mapped[str] = mapped_column("contexto", Text)
    decision: Mapped[str] = mapped_column("decisao", Text)
    alternatives_considered: Mapped[list] = mapped_column("alternativas_consideradas", JSON, default=list)
    consequences: Mapped[str] = mapped_column("consequencias", Text, default="")
    is_adr: Mapped[bool] = mapped_column("e_adr", Boolean, default=False)
    status: Mapped[str] = mapped_column(String(50), default="proposed")
    related_docs: Mapped[list] = mapped_column("documentos_relacionados", JSON, default=list)
    created_at: Mapped[datetime] = mapped_column("criado_em", DateTime, default=_utcnow)


class KnowledgeEntryModel(Base):
    __tablename__ = "entradas_conhecimento"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column("projeto_id", ForeignKey("projetos.id"), index=True)
    demand_id: Mapped[int] = mapped_column("demanda_id", ForeignKey("demandas.id"), index=True)
    title: Mapped[str] = mapped_column("titulo", String(500))
    status: Mapped[str] = mapped_column(String(50))
    context: Mapped[str] = mapped_column("contexto", Text)
    symptoms: Mapped[str | None] = mapped_column("sintomas", Text, nullable=True)
    root_cause: Mapped[str | None] = mapped_column("causa_raiz", Text, nullable=True)
    fix_or_alternatives: Mapped[str | None] = mapped_column("correcao_ou_alternativas", Text, nullable=True)
    committee_ref_id: Mapped[int | None] = mapped_column(
        "referencia_comite_id", ForeignKey("decisoes_comite.id"), nullable=True
    )
    lessons_learned: Mapped[str | None] = mapped_column("licoes_aprendidas", Text, nullable=True)
    docs_to_update: Mapped[list] = mapped_column("documentos_para_atualizar", JSON, default=list)
    promoted_doc_id: Mapped[int | None] = mapped_column(
        "documento_promovido_id", ForeignKey("artefatos_documento.id"), nullable=True
    )
    archived: Mapped[bool] = mapped_column("arquivado", Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column("criado_em", DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column("atualizado_em", DateTime, default=_utcnow, onupdate=_utcnow)


class LearningHistoryEntryModel(Base):
    __tablename__ = "entradas_historico_aprendizado"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column("projeto_id", ForeignKey("projetos.id"), index=True)
    date: Mapped[datetime] = mapped_column("data", DateTime)
    theme: Mapped[str] = mapped_column("tema", String(500))
    level: Mapped[int] = mapped_column("nivel", Integer, default=1)
    source_demand_id: Mapped[int] = mapped_column("demanda_origem_id", ForeignKey("demandas.id"))
    selection_criterion: Mapped[str] = mapped_column("criterio_selecao", String(50))
    created_at: Mapped[datetime] = mapped_column("criado_em", DateTime, default=_utcnow)


class MentorReviewModel(Base):
    """Modo Mentor (post-delivery explanation + quiz) — see domain/entities.py:MentorReview.
    Entirely additive/orphanable: if `Project.mentor_review_mode_enabled` is later turned off, rows
    here simply stop being written and stop being read (routes_mentor_review.py checks the flag),
    never breaking any existing read path that doesn't know this table exists."""

    __tablename__ = "revisoes_mentor"
    __table_args__ = (UniqueConstraint("demanda_id", name="uq_mentor_review_demand"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column("projeto_id", ForeignKey("projetos.id"), index=True)
    demand_id: Mapped[int] = mapped_column("demanda_id", ForeignKey("demandas.id"), index=True)
    explanation_markdown: Mapped[str] = mapped_column("markdown_explicacao", Text)
    quiz_json: Mapped[list] = mapped_column(JSON, default=list)
    answers_json: Mapped[list | None] = mapped_column("respostas_json", JSON, nullable=True)
    needs_observation: Mapped[bool] = mapped_column("precisa_observacao", Boolean, default=False)
    # See domain/entities.py:MentorReview.answered_by/answered_by_level for the rationale.
    answered_by: Mapped[str | None] = mapped_column("respondido_por", String(255), nullable=True)
    answered_by_level: Mapped[str | None] = mapped_column("nivel_respondente", String(50), nullable=True)
    created_at: Mapped[datetime] = mapped_column("criado_em", DateTime, default=_utcnow)
    answered_at: Mapped[datetime | None] = mapped_column("respondido_em", DateTime, nullable=True)


class DocumentArtifactModel(Base):
    __tablename__ = "artefatos_documento"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column("projeto_id", ForeignKey("projetos.id"), index=True)
    demand_id: Mapped[int | None] = mapped_column("demanda_id", ForeignKey("demandas.id"), nullable=True, index=True)
    doc_type: Mapped[str] = mapped_column("tipo_documento", String(50))
    title: Mapped[str] = mapped_column("titulo", String(500))
    source_markdown: Mapped[str] = mapped_column("markdown_origem", Text)
    rendered_formats: Mapped[dict] = mapped_column("formatos_renderizados", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column("criado_em", DateTime, default=_utcnow)


class EvolutionSuggestionModel(Base):
    """Módulo 15 (Inteligência Evolutiva): one row per (project, specialist, change_type)
    pattern ever detected — the unique constraint is the DB-level half of the dedup contract
    described on domain/entities.py:EvolutionSuggestion; `status`/`reviewed_at` are the only
    fields ever updated after creation."""

    __tablename__ = "sugestoes_evolucao"
    __table_args__ = (
        UniqueConstraint("projeto_id", "chave_especialista", "tipo_mudanca", name="uq_evolution_suggestion_pattern"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column("projeto_id", ForeignKey("projetos.id"), index=True)
    specialist_key: Mapped[str] = mapped_column("chave_especialista", String(100))
    change_type: Mapped[str] = mapped_column("tipo_mudanca", String(100))
    pattern_description: Mapped[str] = mapped_column("descricao_padrao", Text)
    supporting_round_count: Mapped[int] = mapped_column("contagem_rodadas_suporte", Integer)
    evidence_committee_decision_ids: Mapped[list] = mapped_column("ids_decisoes_comite_evidencia", JSON, default=list)
    suggested_action: Mapped[str] = mapped_column("acao_sugerida", Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="proposed", index=True)
    created_at: Mapped[datetime] = mapped_column("criado_em", DateTime, default=_utcnow)
    reviewed_at: Mapped[datetime | None] = mapped_column("revisado_em", DateTime, nullable=True)


class DeploymentRunModel(Base):
    """Módulo de Implantação: applies (action="deploy") or undoes (action="revert") one
    committee-approved demand's change against Project.deployment_profile's configured steps.
    Mutated in place as steps complete (steps_json grows), unlike AuditRun/CommitteeDecision's
    create-only convention — see domain/ports.py:DeploymentRepository."""

    __tablename__ = "implantacoes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column("projeto_id", ForeignKey("projetos.id"), index=True)
    demand_id: Mapped[int] = mapped_column("demanda_id", ForeignKey("demandas.id"), index=True)
    action: Mapped[str] = mapped_column("acao", String(20), default="deploy")
    status: Mapped[str] = mapped_column(String(50), default="pending")
    steps_json: Mapped[list] = mapped_column("passos_json", JSON, default=list)
    backup_refs_json: Mapped[dict] = mapped_column("referencias_backup_json", JSON, default=dict)
    targets_json: Mapped[list | None] = mapped_column("alvos_json", JSON, nullable=True)
    reverted_by_run_id: Mapped[int | None] = mapped_column(
        "revertido_pela_implantacao_id", ForeignKey("implantacoes.id"), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column("iniciado_em", DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column("finalizado_em", DateTime, nullable=True)
    error: Mapped[str | None] = mapped_column("erro", Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column("criado_em", DateTime, default=_utcnow)


class CodeAccessLogModel(Base):
    """Log de auditoria das pesquisas em código-fonte — see domain/entities.py:CodeAccessLogEntry.
    Append-only: one row per real repository-read event (Context Engine, git-diff review, Auditor,
    Secret Scanner), never mutated."""

    __tablename__ = "log_acesso_codigo"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column("projeto_id", ForeignKey("projetos.id"), index=True)
    source: Mapped[str] = mapped_column("origem", String(50))
    repository_path: Mapped[str | None] = mapped_column("caminho_repositorio", String(1000), nullable=True)
    files_touched_count: Mapped[int] = mapped_column("total_arquivos", Integer, default=0)
    demand_id: Mapped[int | None] = mapped_column("demanda_id", ForeignKey("demandas.id"), nullable=True)
    detail: Mapped[str | None] = mapped_column("detalhe", Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column("criado_em", DateTime, default=_utcnow)


class SystemWarningModel(Base):
    """Plano de Saneamento M6 (2026-10-10) — see domain/entities.py:SystemWarningEntry.
    Append-only: one row per non-fatal failure this codebase swallowed on purpose, never mutated.
    Global (no project FK is required) — some sources aren't tied to any one project."""

    __tablename__ = "avisos_sistema"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column("origem", String(200))
    message: Mapped[str] = mapped_column("mensagem", Text)
    project_id: Mapped[int | None] = mapped_column("projeto_id", ForeignKey("projetos.id"), nullable=True, index=True)
    demand_id: Mapped[int | None] = mapped_column("demanda_id", ForeignKey("demandas.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column("criado_em", DateTime, default=_utcnow, index=True)


class DemandFileArtifactModel(Base):
    """Full-file content a demand changed — see domain/entities.py:DemandFileArtifact. `content`
    is nullable: a git-diff artifact starts with it unset (only `file_path` is known at
    submission) until materialize_demand_artifacts fetches it via `git show` at approval time."""

    __tablename__ = "arquivos_demanda"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    demand_id: Mapped[int] = mapped_column("demanda_id", ForeignKey("demandas.id"), index=True)
    file_path: Mapped[str] = mapped_column("caminho_arquivo", String(1000))
    source: Mapped[str] = mapped_column("origem", String(20))
    content: Mapped[str | None] = mapped_column("conteudo", Text, nullable=True)
    written_at: Mapped[datetime | None] = mapped_column("escrito_em", DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column("criado_em", DateTime, default=_utcnow)


class CredentialModel(Base):
    """Secrets (API keys, passwords, tokens) normally sourced from .env, encrypted at rest via
    Windows DPAPI (infrastructure/security/dpapi.py) — see
    docs/decisions/0022-credential-storage-dpapi-encrypted-database.md. No domain entity/port:
    this is deployment infrastructure, not a pipeline business object — psycortex.config.
    get_settings() reads this table directly (infrastructure/security/credential_store.py) to
    overlay DB-stored values on top of .env, which remains the fallback when a key has no row
    here. `key` is one of infrastructure/security/credential_store.py:CREDENTIAL_SETTINGS_FIELDS
    (e.g. "ANTHROPIC_API_KEY"), not a Settings field name."""

    __tablename__ = "credenciais"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column("chave", String(100), unique=True, index=True)
    encrypted_value: Mapped[bytes] = mapped_column("valor_criptografado", LargeBinary)
    updated_at: Mapped[datetime] = mapped_column("atualizado_em", DateTime, default=_utcnow, onupdate=_utcnow)
