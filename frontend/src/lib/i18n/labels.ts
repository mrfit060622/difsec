// Display-only translation for enum values that come from the backend in English
// (psycortex/domain/enums.py): the stored value never changes, only what's rendered. Falls back
// to the raw value (title-cased) for anything not listed here, so a new backend enum member never
// breaks rendering, it just shows up untranslated until someone adds it here.

function titleCaseFallback(value: string): string {
  return value.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase())
}

const STATUS_LABELS: Record<string, string> = {
  pending: "Pendente",
  running: "Em execução",
  completed: "Concluído",
  needs_human_review: "Precisa de revisão humana",
  needs_more_info: "Precisa de mais informações",
  paused: "Pausada",
  failed: "Falhou",
  rejected: "Reprovada",
}

const STAGE_TYPE_LABELS: Record<string, string> = {
  intake: "Recepção",
  routing: "Roteamento",
  specialist_execution: "Especialistas",
  committee: "Comitê",
  documentation: "Documentação",
  knowledge_registration: "Registro de conhecimento",
  mentor: "Mentor",
  completion: "Conclusão",
}

const SEVERITY_LABELS: Record<string, string> = {
  low: "Baixa",
  medium: "Média",
  high: "Alta",
  critical: "Crítica",
}

const CATEGORY_LABELS: Record<string, string> = {
  architecture: "Arquitetura",
  security: "Segurança",
  quality: "Qualidade",
  performance: "Performance",
  consistency: "Consistência",
}

const SPECIALIST_ROLE_LABELS: Record<string, string> = {
  implementer: "Implementador",
  advisor: "Consultor",
}

const SELECTION_CRITERION_LABELS: Record<string, string> = {
  critical_concept: "Conceito crítico",
  misunderstood: "Conceito mal compreendido",
  recurring: "Tema recorrente",
  architecturally_strategic: "Estratégico para a arquitetura",
  modern_trend: "Tendência moderna",
  future_capability: "Capacidade futura",
}

const EVOLUTION_STATUS_LABELS: Record<string, string> = {
  proposed: "Proposto",
  accepted: "Aceito",
  dismissed: "Descartado",
}

const MODEL_TIER_LABELS: Record<string, string> = {
  economy: "Econômico",
  standard: "Padrão",
  premium: "Premium",
}

// Matches the `name` field of every entry in psycortex/infrastructure/context/secret_patterns.yaml
const SECRET_PATTERN_LABELS: Record<string, string> = {
  aws_access_key_id: "Chave de acesso AWS",
  google_api_key: "API key do Google",
  github_token: "Token do GitHub",
  slack_token: "Token do Slack",
  stripe_key: "Chave do Stripe",
  anthropic_api_key: "API key da Anthropic",
  openai_api_key: "API key da OpenAI",
  jwt: "Token JWT",
  private_key_block: "Bloco de chave privada",
  url_credentials: "Credencial embutida em URL",
  generic_secret_assignment: "Atribuição genérica de senha/token",
}

const CODE_ACCESS_SOURCE_LABELS: Record<string, string> = {
  context_engine: "Contexto (especialistas)",
  git_diff_review: "Revisão via git diff",
  audit: "Auditoria",
  secret_scan: "Scanner de segredos",
}

function translate(map: Record<string, string>, value: string): string {
  return map[value] ?? titleCaseFallback(value)
}

export const t = {
  status: (value: string) => translate(STATUS_LABELS, value),
  stageType: (value: string) => translate(STAGE_TYPE_LABELS, value),
  severity: (value: string) => translate(SEVERITY_LABELS, value),
  category: (value: string) => translate(CATEGORY_LABELS, value),
  specialistRole: (value: string) => translate(SPECIALIST_ROLE_LABELS, value),
  selectionCriterion: (value: string) => translate(SELECTION_CRITERION_LABELS, value),
  evolutionStatus: (value: string) => translate(EVOLUTION_STATUS_LABELS, value),
  modelTier: (value: string) => translate(MODEL_TIER_LABELS, value),
  secretPatternName: (value: string) => translate(SECRET_PATTERN_LABELS, value),
  codeAccessSource: (value: string) => translate(CODE_ACCESS_SOURCE_LABELS, value),
}
