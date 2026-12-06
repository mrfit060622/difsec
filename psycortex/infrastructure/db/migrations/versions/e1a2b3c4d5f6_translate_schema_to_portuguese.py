"""translate table/column names to Portuguese

User decision (2026-09-12): the DB schema itself (table/column names, visible to a DBA or
auditor inspecting the database directly) should read in Portuguese. Every Python identifier
(ORM attribute names, dataclass fields, repository methods) is deliberately untouched — only the
`name=` SQLAlchemy gives each mapped_column/table changes, via plain rename operations (no type
change, no data loss). See psycortex/infrastructure/db/models.py's module docstring.

Column names not listed here (id, slug, status, quiz_json, ...) were kept as-is on purpose —
either already language-neutral or a common loanword in Portuguese technical/business usage.

Revision ID: e1a2b3c4d5f6
Revises: b1f3a9c2d7e4
Create Date: 2026-09-12 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'e1a2b3c4d5f6'
down_revision: Union[str, Sequence[str], None] = 'b1f3a9c2d7e4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# (old_table_name, new_table_name) — order matters for FK dependencies under some dialects, but
# rename_table doesn't touch FK constraints themselves (they follow the table), so any order works.
_TABLE_RENAMES: list[tuple[str, str]] = [
    ("projects", "projetos"),
    ("specialist_definitions", "definicoes_especialistas"),
    ("demands", "demandas"),
    ("pipeline_runs", "execucoes_pipeline"),
    ("pipeline_stages", "etapas_pipeline"),
    ("audit_runs", "execucoes_auditoria"),
    ("audit_findings", "achados_auditoria"),
    ("specialist_executions", "execucoes_especialistas"),
    ("playbook_snapshots", "snapshots_playbook"),
    ("committee_decisions", "decisoes_comite"),
    ("researched_components", "componentes_pesquisados"),
    ("technical_decisions", "decisoes_tecnicas"),
    ("knowledge_entries", "entradas_conhecimento"),
    ("learning_history_entries", "entradas_historico_aprendizado"),
    ("mentor_reviews", "revisoes_mentor"),
    ("document_artifacts", "artefatos_documento"),
    ("evolution_suggestions", "sugestoes_evolucao"),
]

# Keyed by the NEW table name — column renames run after tables are already renamed.
_COLUMN_RENAMES: dict[str, list[tuple[str, str]]] = {
    "projetos": [
        ("name", "nome"),
        ("docgen_config", "configuracao_docgen"),
        ("repository_path", "caminho_repositorio"),
        ("github_repo", "repositorio_github"),
        ("mentor_review_mode_enabled", "modo_revisao_mentor_habilitado"),
        ("created_at", "criado_em"),
    ],
    "definicoes_especialistas": [
        ("project_id", "projeto_id"),
        ("key", "chave"),
        ("role", "papel"),
        ("system_prompt_body", "corpo_prompt_sistema"),
        ("trigger_keywords", "palavras_chave_gatilho"),
        ("trigger_demand_types", "tipos_demanda_gatilho"),
        ("reference_docs", "documentos_referencia"),
        ("is_committee_eligible", "elegivel_comite"),
        ("always_include_in_committee_for", "sempre_incluir_comite_para"),
        ("model_override", "sobrescrita_modelo"),
        ("model_tier", "nivel_modelo"),
        ("version", "versao"),
        ("active", "ativo"),
    ],
    "demandas": [
        ("project_id", "projeto_id"),
        ("title", "titulo"),
        ("description", "descricao"),
        ("submitted_by", "submetido_por"),
        ("created_at", "criado_em"),
        ("completed_at", "concluido_em"),
    ],
    "execucoes_pipeline": [
        ("demand_id", "demanda_id"),
        ("started_at", "iniciado_em"),
        ("finished_at", "finalizado_em"),
    ],
    "etapas_pipeline": [
        ("pipeline_run_id", "execucao_pipeline_id"),
        ("stage_type", "tipo_etapa"),
        ("round_number", "numero_rodada"),
        ("started_at", "iniciado_em"),
        ("finished_at", "finalizado_em"),
        ("input_json", "entrada_json"),
        ("output_json", "saida_json"),
        ("error", "erro"),
    ],
    "execucoes_auditoria": [
        ("project_id", "projeto_id"),
        ("started_at", "iniciado_em"),
        ("finished_at", "finalizado_em"),
        ("error", "erro"),
    ],
    "achados_auditoria": [
        ("audit_run_id", "execucao_auditoria_id"),
        ("specialist_key", "chave_especialista"),
        ("severity", "severidade"),
        ("category", "categoria"),
        ("location", "localizacao"),
        ("description", "descricao"),
        ("recommendation", "recomendacao"),
        ("confidence", "confianca"),
        ("created_at", "criado_em"),
    ],
    "execucoes_especialistas": [
        ("pipeline_stage_id", "etapa_pipeline_id"),
        ("audit_run_id", "execucao_auditoria_id"),
        ("specialist_id", "especialista_id"),
        ("specialist_key_snapshot", "chave_especialista_snapshot"),
        ("specialist_role_snapshot", "papel_especialista_snapshot"),
        ("prompt_sent", "prompt_enviado"),
        ("raw_output", "saida_bruta"),
        ("model_used", "modelo_usado"),
        ("provider_used", "provedor_usado"),
        ("started_at", "iniciado_em"),
        ("finished_at", "finalizado_em"),
        ("usage_json", "uso_json"),
        ("error", "erro"),
        ("confidence", "confianca"),
        ("confidence_rationale", "justificativa_confianca"),
        ("playbook_snapshot_hash", "hash_snapshot_playbook"),
        ("via_batch", "via_lote"),
    ],
    "snapshots_playbook": [
        ("project_id", "projeto_id"),
        ("content_hash", "hash_conteudo"),
        ("specialist_key", "chave_especialista"),
        ("playbook_ids", "ids_playbooks"),
        ("guidance_text", "texto_orientacao"),
        ("first_seen_at", "primeira_ocorrencia_em"),
    ],
    "decisoes_comite": [
        ("pipeline_run_id", "execucao_pipeline_id"),
        ("round_number", "numero_rodada"),
        ("change_types", "tipos_mudanca"),
        ("participating_specialist_ids", "ids_especialistas_participantes"),
        ("individual_verdicts", "veredictos_individuais"),
        ("consolidated_verdict", "veredicto_consolidado"),
        ("summary", "resumo"),
        ("approved_items", "itens_aprovados"),
        ("rejected_items", "itens_rejeitados"),
        ("risks", "riscos"),
        ("pending_items", "itens_pendentes"),
        ("recommendations", "recomendacoes"),
        ("created_at", "criado_em"),
    ],
    "componentes_pesquisados": [
        ("demand_id", "demanda_id"),
        ("name", "nome"),
        ("kind", "tipo"),
        ("reason", "motivo"),
        ("responsible_specialist_id", "especialista_responsavel_id"),
        ("adopted_solution", "solucao_adotada"),
        ("created_at", "criado_em"),
    ],
    "decisoes_tecnicas": [
        ("project_id", "projeto_id"),
        ("demand_id", "demanda_id"),
        ("scope", "escopo"),
        ("title", "titulo"),
        ("context", "contexto"),
        ("decision", "decisao"),
        ("alternatives_considered", "alternativas_consideradas"),
        ("consequences", "consequencias"),
        ("is_adr", "e_adr"),
        ("related_docs", "documentos_relacionados"),
        ("created_at", "criado_em"),
    ],
    "entradas_conhecimento": [
        ("project_id", "projeto_id"),
        ("demand_id", "demanda_id"),
        ("title", "titulo"),
        ("context", "contexto"),
        ("symptoms", "sintomas"),
        ("root_cause", "causa_raiz"),
        ("fix_or_alternatives", "correcao_ou_alternativas"),
        ("committee_ref_id", "referencia_comite_id"),
        ("lessons_learned", "licoes_aprendidas"),
        ("docs_to_update", "documentos_para_atualizar"),
        ("promoted_doc_id", "documento_promovido_id"),
        ("archived", "arquivado"),
        ("created_at", "criado_em"),
        ("updated_at", "atualizado_em"),
    ],
    "entradas_historico_aprendizado": [
        ("project_id", "projeto_id"),
        ("date", "data"),
        ("theme", "tema"),
        ("level", "nivel"),
        ("source_demand_id", "demanda_origem_id"),
        ("selection_criterion", "criterio_selecao"),
        ("created_at", "criado_em"),
    ],
    "revisoes_mentor": [
        ("project_id", "projeto_id"),
        ("demand_id", "demanda_id"),
        ("explanation_markdown", "markdown_explicacao"),
        ("answers_json", "respostas_json"),
        ("needs_observation", "precisa_observacao"),
        ("created_at", "criado_em"),
        ("answered_at", "respondido_em"),
    ],
    "artefatos_documento": [
        ("project_id", "projeto_id"),
        ("demand_id", "demanda_id"),
        ("doc_type", "tipo_documento"),
        ("title", "titulo"),
        ("source_markdown", "markdown_origem"),
        ("rendered_formats", "formatos_renderizados"),
        ("created_at", "criado_em"),
    ],
    "sugestoes_evolucao": [
        ("project_id", "projeto_id"),
        ("specialist_key", "chave_especialista"),
        ("change_type", "tipo_mudanca"),
        ("pattern_description", "descricao_padrao"),
        ("supporting_round_count", "contagem_rodadas_suporte"),
        ("evidence_committee_decision_ids", "ids_decisoes_comite_evidencia"),
        ("suggested_action", "acao_sugerida"),
        ("created_at", "criado_em"),
        ("reviewed_at", "revisado_em"),
    ],
}


def upgrade() -> None:
    """Upgrade schema."""
    for old_table, new_table in _TABLE_RENAMES:
        op.rename_table(old_table, new_table)
    for table, columns in _COLUMN_RENAMES.items():
        for old_col, new_col in columns:
            op.alter_column(table, old_col, new_column_name=new_col)


def downgrade() -> None:
    """Downgrade schema."""
    for table, columns in _COLUMN_RENAMES.items():
        for old_col, new_col in columns:
            op.alter_column(table, new_col, new_column_name=old_col)
    for old_table, new_table in reversed(_TABLE_RENAMES):
        op.rename_table(new_table, old_table)
