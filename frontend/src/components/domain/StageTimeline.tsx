import { useState } from "react"
import { Check, Loader2, Rocket, X, Clock } from "lucide-react"
import { cn } from "../../lib/utils"
import { t } from "../../lib/i18n/labels"
import { formatDateTime, formatDuration } from "../../lib/utils"
import { Badge, StatusBadge } from "../ui/Badge"
import { Button } from "../ui/Button"
import { DeploymentStatusCard } from "./DeploymentStatusCard"
import { useDeploymentDetail } from "../../lib/api/queries"
import type { PipelineStage, SpecialistExecution } from "../../lib/api/types"

// Synthetic 9th item, not a real PipelineStage: implantação é um evento separado e opcional
// (nunca bloqueia a conclusão da demanda), disparado por um humano, não pela orquestração de IA
// — por isso fica visualmente acoplada à esteira (mesma fileira, mesmo padrão de bolinha
// clicável + painel inline) mas com um conector tracejado que a distingue das etapas do pipeline.
const DEPLOYMENT_KEY = "deployment"

const STAGE_ORDER = [
  "intake",
  "routing",
  "specialist_execution",
  "committee",
  "documentation",
  "knowledge_registration",
  "mentor",
  "completion",
]

// These two stage types run one or more specialists sequentially — the ones ADR-0030's
// per-execution commit makes visible mid-round, agent by agent.
const AGENT_STAGE_TYPES = new Set(["specialist_execution", "committee"])

function IconFor({ status }: { status: PipelineStage["status"] }) {
  if (status === "completed") return <Check className="size-3.5" />
  if (status === "running") return <Loader2 className="size-3.5 animate-spin" />
  if (status === "failed") return <X className="size-3.5" />
  return <Clock className="size-3.5" />
}

const dotClasses: Record<PipelineStage["status"], string> = {
  completed: "bg-[var(--color-success)] text-white",
  running: "bg-[var(--color-info)] text-white",
  failed: "bg-[var(--color-danger)] text-white",
  pending: "bg-[var(--color-border)] text-[var(--color-text-faint)]",
}

function routedSpecialistKeys(stage: PipelineStage): string[] {
  const keys = stage.output_json?.selected_specialist_keys
  return Array.isArray(keys) ? keys.filter((k): k is string => typeof k === "string") : []
}

interface ProjectContextOutput {
  repository_path: string | null
  detected_languages?: string[]
  file_count_scanned?: number
  truncated?: boolean
  skipped_general_scan_diff_already_embedded?: boolean
}

function projectContextOf(stage: PipelineStage): ProjectContextOutput | null {
  const raw = stage.output_json?.project_context
  if (!raw || typeof raw !== "object") return null
  return raw as ProjectContextOutput
}

// Explicit, always-rendered (never silently absent): a saved-but-unresolved Project.repository_path/
// github_repo — the exact bug that produced this — must never leave a human guessing whether the
// repository was actually consulted for a given round, and must never leave the specialist itself
// improvising an explanation of why it has no code visibility.
function RepositoryContextNotice({ stage }: { stage: PipelineStage }) {
  const ctx = projectContextOf(stage)
  if (!ctx) return null
  if (!ctx.repository_path) {
    return (
      <p className="mt-2.5 text-[var(--color-text-muted)]">
        <span className="font-medium text-[var(--color-text)]">Repositório consultado:</span> não. Nenhum
        repositório foi resolvido para este projeto neste momento (confira em Configurações se o caminho local ou
        a URL remota estão salvos e a conexão testa com sucesso).
      </p>
    )
  }
  if (ctx.skipped_general_scan_diff_already_embedded) {
    return (
      <p className="mt-2.5 text-[var(--color-text-muted)]">
        <span className="font-medium text-[var(--color-text)]">Repositório consultado:</span> escaneamento geral
        pulado de propósito — esta demanda já traz o diff completo no próprio texto, que é o escopo inteiro desta
        análise (não uma amostra mais ampla do código).
      </p>
    )
  }
  const languages = ctx.detected_languages?.length ? ctx.detected_languages.join(", ") : "não detectadas"
  return (
    <p className="mt-2.5 text-[var(--color-text-muted)]">
      <span className="font-medium text-[var(--color-text)]">Repositório consultado:</span> sim, {ctx.repository_path}{" "}
      ({ctx.file_count_scanned ?? 0} arquivo(s) escaneado(s), linguagens: {languages}
      {ctx.truncated ? ", contexto truncado por tamanho" : ""})
    </p>
  )
}

function StageDetailPanel({ stage, executions }: { stage: PipelineStage; executions: SpecialistExecution[] }) {
  const duration =
    stage.started_at && stage.finished_at
      ? formatDuration((new Date(stage.finished_at).getTime() - new Date(stage.started_at).getTime()) / 1000)
      : stage.status === "running"
        ? "em andamento"
        : "n/a"
  const routedKeys = stage.stage_type === "routing" ? routedSpecialistKeys(stage) : []

  return (
    <div className="mt-2 rounded-md border border-[var(--color-border)] bg-[var(--color-bg)] p-3 text-xs">
      <div className="mb-2 flex items-center justify-between">
        <span className="font-medium text-[var(--color-text)]">{t.stageType(stage.stage_type)}</span>
        <StatusBadge status={stage.status} />
      </div>
      <p className="text-[var(--color-text-muted)]">
        Início: {stage.started_at ? formatDateTime(stage.started_at) : "—"} · Duração: {duration}
      </p>
      {stage.error && <p className="mt-1.5 text-[var(--color-danger)]">{stage.error}</p>}
      {stage.stage_type === "specialist_execution" && <RepositoryContextNotice stage={stage} />}

      {routedKeys.length > 0 && (
        <div className="mt-2.5">
          <p className="font-medium text-[var(--color-text)]">Especialistas roteados</p>
          <ul className="mt-1 space-y-0.5">
            {routedKeys.map((key) => (
              <li key={key} className="text-[var(--color-text-muted)]">
                {key}
              </li>
            ))}
          </ul>
        </div>
      )}

      {AGENT_STAGE_TYPES.has(stage.stage_type) && (
        <div className="mt-2.5">
          <p className="font-medium text-[var(--color-text)]">Agentes desta etapa</p>
          {executions.length === 0 ? (
            <p className="mt-1 text-[var(--color-text-muted)]">Nenhum agente iniciado ainda.</p>
          ) : (
            <ul className="mt-1 space-y-1">
              {executions.map((exec) => (
                <li key={exec.id} className="rounded bg-[var(--color-surface)] px-2 py-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5">
                      {exec.status === "running" && <Loader2 className="size-3 shrink-0 animate-spin text-[var(--color-info)]" />}
                      <span className="font-medium text-[var(--color-text)]">{exec.specialist_key_snapshot}</span>
                      <span className="text-[var(--color-text-faint)]">({t.specialistRole(exec.specialist_role_snapshot)})</span>
                      {exec.model_used && <span className="text-[var(--color-text-faint)]">· {exec.model_used}</span>}
                    </div>
                    <div className="flex items-center gap-1.5">
                      {exec.blocked && <Badge tone="warning">Bloqueado</Badge>}
                      <StatusBadge status={exec.status} />
                    </div>
                  </div>
                  {exec.blocked && exec.blocked_reason && (
                    <p className="mt-1 text-[var(--color-text-muted)]">{exec.blocked_reason}</p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}

export function StageTimeline({
  stages,
  specialistExecutions,
  slug,
  deployEligible = false,
  latestDeploymentRunId = null,
  onOpenDeploy,
}: {
  stages: PipelineStage[]
  specialistExecutions: SpecialistExecution[]
  slug?: string
  deployEligible?: boolean
  latestDeploymentRunId?: number | null
  onOpenDeploy?: () => void
}) {
  const [expandedType, setExpandedType] = useState<string | null>(null)
  const byType = new Map(stages.map((s) => [s.stage_type, s]))
  const expandedStage = expandedType && expandedType !== DEPLOYMENT_KEY ? byType.get(expandedType as PipelineStage["stage_type"]) : undefined
  const showDeploymentDot = !!slug && (deployEligible || !!latestDeploymentRunId)
  const latestDeploymentRun = useDeploymentDetail(slug ?? "", latestDeploymentRunId).data
  const deploymentStatusRaw = latestDeploymentRun?.status ?? "pending"
  const deploymentStatus: PipelineStage["status"] = (
    ["pending", "running", "completed", "failed"] as const
  ).includes(deploymentStatusRaw as never)
    ? (deploymentStatusRaw as PipelineStage["status"])
    : "pending"

  const handleDeploymentClick = () => {
    if (latestDeploymentRunId) {
      setExpandedType(expandedType === DEPLOYMENT_KEY ? null : DEPLOYMENT_KEY)
    } else {
      onOpenDeploy?.()
    }
  }

  return (
    <div>
      <div className="scrollbar-thin flex items-center gap-1 overflow-x-auto py-2">
        {STAGE_ORDER.map((type, i) => {
          const stage = byType.get(type as PipelineStage["stage_type"])
          const status = stage?.status ?? "pending"
          const isRunning = status === "running"
          const clickable = !!stage
          return (
            <div key={type} className="flex items-center">
              <button
                type="button"
                onClick={() => stage && setExpandedType(expandedType === type ? null : type)}
                disabled={!clickable}
                aria-expanded={expandedType === type}
                className={cn(
                  "flex flex-col items-center gap-1.5 rounded-md p-0.5",
                  clickable ? "cursor-pointer hover:bg-[var(--color-border)]/30" : "cursor-default",
                )}
              >
                <div
                  className={cn(
                    "flex size-7 shrink-0 items-center justify-center rounded-full",
                    dotClasses[status],
                    isRunning && "stage-pulse",
                    expandedType === type && "ring-2 ring-[var(--color-accent)]",
                  )}
                >
                  <IconFor status={status} />
                </div>
                <span className="w-20 text-center text-[10px] leading-tight text-[var(--color-text-muted)]">
                  {t.stageType(type)}
                </span>
                <span
                  className={cn(
                    "w-20 text-center text-[9px] font-medium leading-tight",
                    isRunning ? "text-[var(--color-info)]" : "invisible",
                  )}
                >
                  Em execução
                </span>
              </button>
              {i < STAGE_ORDER.length - 1 && <div className="mx-1 h-px w-6 shrink-0 bg-[var(--color-border)]" />}
            </div>
          )
        })}
        {showDeploymentDot && (
          <div className="flex items-center">
            {/* Conector tracejado: marca visualmente que implantação não é uma etapa obrigatória
                do pipeline, é um evento opcional acoplado depois dele. */}
            <div className="mx-1 h-px w-6 shrink-0 border-t border-dashed border-[var(--color-border)]" />
            <button
              type="button"
              onClick={handleDeploymentClick}
              aria-expanded={expandedType === DEPLOYMENT_KEY}
              className="flex cursor-pointer flex-col items-center gap-1.5 rounded-md p-0.5 hover:bg-[var(--color-border)]/30"
              title={latestDeploymentRunId ? "Ver implantação" : "Implantar esta demanda (opcional)"}
            >
              <div
                className={cn(
                  "flex size-7 shrink-0 items-center justify-center rounded-full",
                  dotClasses[deploymentStatus],
                  deploymentStatus === "running" && "stage-pulse",
                  expandedType === DEPLOYMENT_KEY && "ring-2 ring-[var(--color-accent)]",
                )}
              >
                {latestDeploymentRunId ? <IconFor status={deploymentStatus} /> : <Rocket className="size-3.5" />}
              </div>
              <span className="w-20 text-center text-[10px] leading-tight text-[var(--color-text-muted)]">Implantação</span>
              <span className="w-20 text-center text-[9px] font-medium leading-tight invisible">·</span>
            </button>
          </div>
        )}
      </div>
      {expandedStage && (
        <StageDetailPanel
          stage={expandedStage}
          executions={specialistExecutions.filter((e) => e.pipeline_stage_id === expandedStage.id)}
        />
      )}
      {expandedType === DEPLOYMENT_KEY && latestDeploymentRunId && slug && (
        <div className="mt-2 space-y-2">
          {deployEligible && (
            <div className="flex justify-end">
              <Button size="sm" variant="secondary" onClick={onOpenDeploy}>
                <Rocket className="size-3.5" />
                Nova implantação
              </Button>
            </div>
          )}
          <DeploymentStatusCard slug={slug} deploymentRunId={latestDeploymentRunId} />
        </div>
      )}
    </div>
  )
}
