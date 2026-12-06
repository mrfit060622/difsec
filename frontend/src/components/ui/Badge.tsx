import type { ReactNode } from "react"
import { cn } from "../../lib/utils"
import { t } from "../../lib/i18n/labels"
import type { AuditSeverity, CommitteeVerdict, DemandStatus, StageStatus } from "../../lib/api/types"

type Tone = "neutral" | "success" | "warning" | "danger" | "info" | "accent"

const toneClasses: Record<Tone, string> = {
  neutral: "bg-[var(--color-border)]/50 text-[var(--color-text-muted)]",
  success: "bg-[var(--color-success)]/15 text-[var(--color-success)]",
  warning: "bg-[var(--color-warning)]/15 text-[var(--color-warning)]",
  danger: "bg-[var(--color-danger)]/15 text-[var(--color-danger)]",
  info: "bg-[var(--color-info)]/15 text-[var(--color-info)]",
  accent: "bg-[var(--color-accent)]/15 text-[var(--color-accent)]",
}

export function Badge({ tone = "neutral", children }: { tone?: Tone; children: ReactNode }) {
  return (
    <span className={cn("inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium whitespace-nowrap", toneClasses[tone])}>
      {children}
    </span>
  )
}

const statusTone: Record<DemandStatus | StageStatus, Tone> = {
  pending: "neutral",
  running: "info",
  completed: "success",
  needs_human_review: "warning",
  needs_more_info: "warning",
  paused: "accent",
  failed: "danger",
  rejected: "danger",
}

export function StatusBadge({ status }: { status: DemandStatus | StageStatus }) {
  return <Badge tone={statusTone[status] ?? "neutral"}>{t.status(status)}</Badge>
}

const severityTone: Record<AuditSeverity, Tone> = {
  low: "neutral",
  medium: "warning",
  high: "danger",
  critical: "danger",
}

export function SeverityBadge({ severity }: { severity: AuditSeverity }) {
  return <Badge tone={severityTone[severity]}>{t.severity(severity)}</Badge>
}

const verdictTone: Record<CommitteeVerdict, Tone> = {
  sem_impacto: "neutral",
  aprovado: "success",
  aprovado_com_recomendacoes: "success",
  necessita_ajustes: "warning",
  reprovado: "danger",
  nao_avaliado: "neutral",
  rodada_incompleta: "warning",
}

const verdictLabel: Record<CommitteeVerdict, string> = {
  sem_impacto: "Sem impacto",
  aprovado: "Aprovado",
  aprovado_com_recomendacoes: "Aprovado c/ recomendações",
  necessita_ajustes: "Necessita ajustes",
  reprovado: "Reprovado",
  nao_avaliado: "Não avaliado",
  rodada_incompleta: "Rodada incompleta",
}

export function VerdictBadge({ verdict }: { verdict: CommitteeVerdict }) {
  return <Badge tone={verdictTone[verdict]}>{verdictLabel[verdict]}</Badge>
}

// Broad, keyword-based patterns (secret_patterns.yaml's generic_secret_assignment) have a higher
// false-positive rate than a specific token/key format match; "warning" rather than "danger"
// communicates that difference instead of treating every match as equally certain.
const LOWER_CONFIDENCE_SECRET_PATTERNS = new Set(["generic_secret_assignment"])

export function SecretPatternBadge({ patternName }: { patternName: string }) {
  const tone: Tone = LOWER_CONFIDENCE_SECRET_PATTERNS.has(patternName) ? "warning" : "danger"
  return <Badge tone={tone}>{t.secretPatternName(patternName)}</Badge>
}
