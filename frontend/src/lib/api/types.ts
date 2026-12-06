// Mirrors psycortex/domain/entities.py + domain/enums.py + domain/ports.py (GraphFact) and the
// response shapes the JSON routes under psycortex/interface/api/*.py return via jsonable_encoder.
// Keep this file's field names byte-identical to the backend dataclasses: it is the contract.

export type DemandStatus =
  | "pending"
  | "running"
  | "completed"
  | "needs_human_review"
  | "needs_more_info"
  | "paused"
  | "failed"
  | "rejected"

export type StageType =
  | "intake"
  | "routing"
  | "specialist_execution"
  | "committee"
  | "documentation"
  | "knowledge_registration"
  | "mentor"
  | "completion"

export type StageStatus = "pending" | "running" | "completed" | "failed"

export type CommitteeVerdict =
  | "sem_impacto"
  | "aprovado"
  | "aprovado_com_recomendacoes"
  | "necessita_ajustes"
  | "reprovado"
  | "nao_avaliado"
  | "rodada_incompleta"

export type AuditSeverity = "low" | "medium" | "high" | "critical"
export type AuditCategory = "architecture" | "security" | "quality" | "performance" | "consistency"
export type DocType =
  | "adr"
  | "knowledge_entry"
  | "domain_doc"
  | "committee_opinion"
  | "daily_study"
  | "spec_evaluation"
  | "external_doc"
  | "audit_report"

export type EvolutionStatus = "proposed" | "accepted" | "dismissed"

export type GitDiffTriggerMode = "manual" | "webhook"

export interface Project {
  id: number
  slug: string
  name: string
  repository_path: string | null
  github_repo: string | null
  mentor_review_mode_enabled: boolean
  git_diff_trigger_mode: GitDiffTriggerMode
  deployment_profile: DeploymentProfile
  specialist_concurrency: number
  created_at: string | null
}

export interface SpecialistDefinition {
  id: number
  project_id: number
  key: string
  role: string
  system_prompt_body: string
  trigger_keywords: string[]
  trigger_demand_types: string[]
  reference_docs: string[]
  is_committee_eligible: boolean
  always_include_in_committee_for: string[]
  model_override: string | null
  model_tier: "economy" | "standard" | "premium"
  version: number
  active: boolean
}

export interface Demand {
  id: number
  project_id: number
  title: string
  description: string
  submitted_by: string | null
  submitted_by_level: string | null
  consult_repository: boolean
  status: DemandStatus
  created_at: string | null
  completed_at: string | null
  origin_demand_id: number | null
  analyzed_commit: string | null
  origin_context: string | null
  business_notes: string | null
  evidence_post_error: string | null
}

export interface DemandRef {
  id: number
  title: string
  status: DemandStatus
}

export interface PipelineRun {
  id: number
  demand_id: number
  started_at: string | null
  finished_at: string | null
  status: DemandStatus
}

export interface PipelineStage {
  id: number
  pipeline_run_id: number
  stage_type: StageType
  round_number: number
  status: StageStatus
  started_at: string | null
  finished_at: string | null
  input_json: Record<string, unknown>
  output_json: Record<string, unknown>
  error: string | null
}

export interface SpecialistExecution {
  id: number
  specialist_id: number | null
  specialist_key_snapshot: string
  specialist_role_snapshot: "implementer" | "advisor"
  prompt_sent: string
  raw_output: string
  model_used: string
  pipeline_stage_id: number | null
  audit_run_id: number | null
  started_at: string | null
  finished_at: string | null
  status: StageStatus
  usage_json: {
    input_tokens?: number
    output_tokens?: number
    cache_write_tokens?: number
    cache_read_tokens?: number
  }
  error: string | null
  confidence: number | null
  confidence_rationale: string | null
  playbook_snapshot_hash: string | null
  provider_used: string | null
  via_batch: boolean
  blocked: boolean
  blocked_reason: string | null
}

export interface IndividualVerdict {
  specialist_id: number
  specialist_key: string
  status: CommitteeVerdict
  findings: string
  risks: string
  recommendations: string
  justification: string
  confidence: number | null
}

export interface CommitteeDecision {
  id: number
  pipeline_run_id: number
  round_number: number
  change_types: string[]
  participating_specialist_ids: number[]
  individual_verdicts: IndividualVerdict[]
  consolidated_verdict: CommitteeVerdict
  summary: string
  approved_items: string[]
  rejected_items: string[]
  risks: string[]
  pending_items: string[]
  recommendations: string[]
  created_at: string | null
  approved_by: string | null
  approval_justification: string | null
  approved_at: string | null
  paused_by: string | null
  paused_at: string | null
  rejected_by: string | null
  rejection_justification: string | null
  rejected_at: string | null
}

export interface ResearchedComponent {
  id: number
  demand_id: number
  name: string
  kind: string
  reason: string
  responsible_specialist_id: number | null
  adopted_solution: string
  created_at: string | null
}

export interface TechnicalDecision {
  id: number
  project_id: number
  demand_id: number
  scope: string
  title: string
  context: string
  decision: string
  alternatives_considered: string[]
  consequences: string
  is_adr: boolean
  status: string
  related_docs: string[]
  created_at: string | null
}

export interface KnowledgeEntry {
  id: number
  project_id: number
  demand_id: number
  title: string
  status: string
  context: string
  symptoms: string | null
  root_cause: string | null
  fix_or_alternatives: string | null
  lessons_learned: string | null
  archived: boolean
  created_at: string | null
}

export interface DocumentArtifact {
  id: number
  project_id: number
  demand_id: number | null
  doc_type: DocType
  title: string
  rendered_formats: Record<string, string>
  created_at: string | null
}

export interface GraphFact {
  source_name: string
  target_name: string
  relation: string
  valid_at: string | null
  invalid_at: string | null
}

export interface LearningHistoryEntry {
  id: number
  project_id: number
  date: string
  theme: string
  level: number
  source_demand_id: number
  selection_criterion: string
  created_at: string | null
}

export interface DemandTrace {
  demand: Demand
  origin_demand: DemandRef | null
  correction_demands: DemandRef[]
  pipeline_run: PipelineRun | null
  stages: PipelineStage[]
  specialist_executions: SpecialistExecution[]
  committee_decisions: CommitteeDecision[]
  researched_components: ResearchedComponent[]
  technical_decisions: TechnicalDecision[]
  knowledge_entries: KnowledgeEntry[]
  documents: DocumentArtifact[]
  learning_history: LearningHistoryEntry[]
  graph_facts: GraphFact[]
}

export interface AuditRun {
  id: number
  project_id: number
  status: StageStatus
  started_at: string | null
  finished_at: string | null
  error: string | null
}

export interface AuditFinding {
  id: number
  audit_run_id: number
  specialist_key: string
  severity: AuditSeverity
  category: AuditCategory
  location: string
  description: string
  recommendation: string
  confidence: number | null
  created_at: string | null
}

export interface AuditCostSummary {
  actual_cost_usd: number
  potential_batch_cost_usd: number
  missed_batch_savings_usd: number
  priced_call_count: number
  unpriced_call_count: number
  batch_call_count: number
}

export interface AuditRunDetail {
  run: AuditRun
  findings: AuditFinding[]
  cost_summary?: AuditCostSummary
}

export interface SecretScanRun {
  id: number
  project_id: number
  status: StageStatus
  files_scanned: number
  findings_count: number
  started_at: string | null
  finished_at: string | null
  error: string | null
}

export interface SecretScanFinding {
  id: number
  scan_run_id: number
  file_path: string
  line_number: number
  pattern_name: string
  created_at: string | null
}

export interface SecretScanRunDetail {
  run: SecretScanRun
  findings: SecretScanFinding[]
}

export interface ProjectMetrics {
  demand_counts_by_status: Record<string, number>
  average_pipeline_seconds: number | null
  average_stage_seconds: Record<string, number>
  committee_first_round_approval_rate: number | null
  committee_first_round_total: number
  total_cost_usd: number
  cost_by_specialist_usd: Record<string, number>
  cost_by_month_usd: Record<string, number>
  cost_by_demand_usd: Record<string, number>
  cache_hit_rate: number | null
  priced_call_count: number
  unpriced_call_count: number
}

export interface DecisionRecordView {
  demand_title: string
  decided_at: string
  specialist_role: string
  decision_type: "specialist_analysis" | "committee_verdict"
  summary: string
  confidence: number | null
  playbook_snapshot_hash: string | null
  outcome: string | null
}

export interface EvolutionSuggestion {
  id: number
  project_id: number
  specialist_key: string
  change_type: string
  pattern_description: string
  supporting_round_count: number
  evidence_committee_decision_ids: number[]
  suggested_action: string
  status: EvolutionStatus
  created_at: string | null
  reviewed_at: string | null
}

export interface MentorReviewQuizQuestion {
  question: string
  options: string[]
  correct_index: number
}

export interface MentorReview {
  id: number
  project_id: number
  demand_id: number
  explanation_markdown: string
  quiz: MentorReviewQuizQuestion[]
  answers: number[] | null
  needs_observation: boolean
  answered_by: string | null
  answered_by_level: string | null
  created_at: string | null
  answered_at: string | null
}

export interface CodeAccessLogEntry {
  id: number
  project_id: number
  source: string
  repository_path: string | null
  files_touched_count: number
  demand_id: number | null
  detail: string | null
  created_at: string | null
}

export interface SystemWarningEntry {
  id: number
  source: string
  message: string
  project_id: number | null
  demand_id: number | null
  created_at: string | null
}

export interface SkillSummary {
  analyst: string
  total_answered: number
  correct_count: number
  total_questions: number
  accuracy: number | null
  latest_level: string | null
  latest_answered_at: string | null
}

export interface PlatformSettings {
  ai: {
    provider: string
    anthropic_model: string
    openai_model: string
    anthropic_api_key_configured: boolean
    openai_api_key_configured: boolean
    model_tiers: Record<string, Record<string, string>>
  }
  committee: {
    round_cap: number
    selective_triage_enabled: boolean
  }
  audit: {
    batch_poll_interval_seconds: number
    batch_poll_timeout_seconds: number
  }
  mentor: {
    review_timeout_seconds: number
  }
  database: {
    url_redacted: string
  }
  graph_memory: {
    neo4j_uri: string
    neo4j_user: string
    neo4j_password_configured: boolean
  }
  integrations: {
    github_token_configured: boolean
  }
  auth: {
    enabled: boolean
    username: string
  }
}

export type DeploymentTargetType = "iis" | "windows_service" | "database"

// ADR-0035: one project can have many deployment targets (the real environment this runs
// against has 18 IIS applications and ~28 Windows services) — every field beyond
// name/type/enabled is only meaningful for that target's own type, so the form only shows the
// fields that apply once a type is chosen.
export interface DeploymentTarget {
  name: string
  type: DeploymentTargetType
  enabled: boolean
  build_command?: string
  publish_dir?: string
  file_backup_dir?: string
  // type: "iis"
  app_pool_name?: string
  physical_path?: string
  // type: "windows_service"
  service_name?: string
  install_path?: string
  // type: "database"
  connection_string?: string
  connection_string_configured?: boolean
  backup_dir?: string
  // Preferred over migration_command: a directory of already-reviewed .sql files, run in
  // filename-sorted order through the same connection_string — no shell command to hand-write,
  // no credentials in an unredacted field. migration_command remains for advanced/legacy cases
  // (e.g. a dotnet-ef-style CLI tool) and is ignored when migration_scripts_dir is set.
  migration_scripts_dir?: string
  migration_command?: string
}

export interface DeploymentProfile {
  targets?: DeploymentTarget[]
}

export interface UpdateProjectSettingsPayload {
  mentor_review_mode_enabled?: boolean
  repository_path?: string | null
  github_repo?: string | null
  git_diff_trigger_mode?: GitDiffTriggerMode
  deployment_profile?: DeploymentProfile
  specialist_concurrency?: number
}

export type DeploymentAction = "deploy" | "revert"

export interface DeploymentStepResult {
  name: string
  status: StageStatus
  started_at: string | null
  finished_at: string | null
  detail: string
  error: string | null
}

export interface DeploymentRun {
  id: number
  project_id: number
  demand_id: number
  action: DeploymentAction
  status: DemandStatus | StageStatus
  steps: DeploymentStepResult[]
  backup_refs: Record<string, string>
  reverted_by_run_id: number | null
  started_at: string | null
  finished_at: string | null
  error: string | null
  created_at: string | null
}

export interface DeploymentStepPlan {
  name: string
  description: string
}

export interface DeploymentPlan {
  allowed: boolean
  reason: string | null
  // True when the Committee's latest verdict is not an approval: the deploy then needs who
  // confirms it and why (deployment_service.DeploymentGate); `reason` explains the verdict.
  override_required?: boolean
  steps: DeploymentStepPlan[]
}

// --- Rule catalog (PLANO-DIFSEC E2 — psycortex/interface/api/routes_rule_catalog.py) ----------

export type RuleStatus = "rascunho" | "aviso" | "ativa" | "inativa"

export interface RuleExample {
  tipo: "certo" | "errado"
  descricao: string
  conteudo: string
}

// Anexo A's JSON shape — the same one export/import uses.
export interface CatalogRule {
  id: string
  nome: string
  categoria: string
  tipo: string
  alvo: string[]
  status: RuleStatus
  versao: number
  parametros: Record<string, unknown>
  severidade: Record<string, string>
  descricao: string
  remediacao: string
  referencia: string | null
  exemplos: RuleExample[]
  atualizado_em?: string | null
  atualizado_por?: string
  tem_verificador?: boolean
}

export interface CatalogMeta {
  tipos: string[]
  status: RuleStatus[]
  severidades: string[]
  situacoes: string[]
  administradores: string[]
}

export interface RuleValidation {
  verificado: boolean
  aprovada: boolean
  mensagem: string
  exemplos: { tipo: string; descricao: string; passou: boolean; detalhe: string }[]
}

export interface RuleSaveResult {
  regra: CatalogRule
  alterada: boolean
  publicada: boolean
  status_pedido: RuleStatus
  validacao: RuleValidation
}

export interface RuleHistoryEntry {
  historico_id: number
  versao: number
  motivo: string
  alterado_por: string
  alterado_em: string | null
  regra: CatalogRule
}

export interface CatalogExport {
  formato: string
  versao_formato: number
  exportado_em: string
  regras: CatalogRule[]
}

export interface CatalogImportItem {
  regra_id: string
  resultado: "criada" | "atualizada" | "sem_mudanca" | "rascunho"
  versao: number
  detalhe: string
}
