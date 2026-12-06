import { useState } from "react"
import { useParams, Link, useNavigate } from "react-router-dom"
import {
  GraduationCap,
  FileText,
  GitBranch,
  Network,
  RefreshCw,
  Rocket,
  ShieldCheck,
  PauseCircle,
  PlayCircle,
  RotateCcw,
  TriangleAlert,
  XCircle,
} from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import {
  useApproveDemand,
  useCreateCorrection,
  useDemandTrace,
  useDeployments,
  usePauseDemand,
  useRedoAnalysis,
  useRejectDemand,
  useReopenDemand,
  useResumeDemand,
  useUpdateBusinessNotes,
} from "../lib/api/queries"
import { Card, CardBody, CardHeader } from "../components/ui/Card"
import { StatusBadge, VerdictBadge } from "../components/ui/Badge"
import { Button } from "../components/ui/Button"
import { Input, Label, Textarea } from "../components/ui/Field"
import { Spinner } from "../components/ui/Spinner"
import { EmptyState } from "../components/ui/EmptyState"
import { StageTimeline } from "../components/domain/StageTimeline"
import { DeployDialog } from "../components/domain/DeployDialog"
import { DiffView } from "../components/domain/DiffView"
import { formatDateTime, formatDuration } from "../lib/utils"
import { t } from "../lib/i18n/labels"
import { documentDownloadUrl } from "../lib/api/client"
import { splitDescription } from "../lib/diff/splitDescription"
import type { CommitteeDecision, Demand, DemandRef, DemandStatus, SpecialistExecution } from "../lib/api/types"

// Mirrors application/correction_service.py:CORRECTABLE_STATUSES.
const CORRECTABLE_STATUSES: DemandStatus[] = ["needs_human_review", "paused", "rejected", "completed"]

function DecisionActionsCard({ slug, demandId, submittedBy }: { slug: string; demandId: number; submittedBy: string | null }) {
  const [name, setName] = useState(submittedBy ?? "")
  const [justification, setJustification] = useState("")
  const pause = usePauseDemand(slug, demandId)
  const approve = useApproveDemand(slug, demandId)
  const reject = useRejectDemand(slug, demandId)

  const anyPending = pause.isPending || approve.isPending || reject.isPending
  const error = pause.error ?? approve.error ?? reject.error

  return (
    <div className="mt-3 space-y-2 rounded-md border border-dashed border-[var(--color-accent)] p-3">
      <p className="flex items-center gap-1.5 text-xs font-medium text-[var(--color-text)]">
        <ShieldCheck className="size-3.5" />
        Este parecer tem recomendações: pause para ir aplicar a ação recomendada, ou aprove/reprove agora
      </p>
      <div>
        <Label>Seu nome</Label>
        <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Seu nome" />
      </div>
      <div>
        <Label>Justificativa (obrigatória para aprovar ou reprovar)</Label>
        <Textarea
          value={justification}
          onChange={(e) => setJustification(e.target.value)}
          placeholder="Por que aprovar ou reprovar apesar do veredito do comitê?"
          rows={2}
        />
      </div>
      {error && <p className="text-xs text-[var(--color-danger)]">{error.message ?? "Falha ao registrar a decisão."}</p>}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          size="sm"
          variant="secondary"
          onClick={() => pause.mutate({ paused_by: name.trim() })}
          isLoading={pause.isPending}
          disabled={anyPending || !name.trim()}
        >
          <PauseCircle className="size-3.5" />
          Pausar (vou aplicar a ação recomendada)
        </Button>
        <Button
          size="sm"
          onClick={() => approve.mutate({ approved_by: name.trim(), justification: justification.trim() })}
          isLoading={approve.isPending}
          disabled={anyPending || !name.trim() || !justification.trim()}
        >
          <ShieldCheck className="size-3.5" />
          Aprovar e continuar
        </Button>
        <Button
          size="sm"
          variant="danger"
          onClick={() => reject.mutate({ rejected_by: name.trim(), justification: justification.trim() })}
          isLoading={reject.isPending}
          disabled={anyPending || !name.trim() || !justification.trim()}
        >
          <XCircle className="size-3.5" />
          Reprovar
        </Button>
      </div>
    </div>
  )
}

function PausedCard({ slug, demandId }: { slug: string; demandId: number }) {
  const resume = useResumeDemand(slug, demandId)
  return (
    <div className="mt-3 space-y-2 rounded-md border border-dashed border-[var(--color-accent)] p-3">
      <p className="flex items-center gap-1.5 text-xs font-medium text-[var(--color-text)]">
        <PauseCircle className="size-3.5" />
        Demanda pausada: retome quando a ação recomendada já tiver sido aplicada
      </p>
      {resume.isError && (
        <p className="text-xs text-[var(--color-danger)]">{resume.error?.message ?? "Falha ao retomar."}</p>
      )}
      <Button size="sm" onClick={() => resume.mutate()} isLoading={resume.isPending}>
        <PlayCircle className="size-3.5" />
        Retomar
      </Button>
    </div>
  )
}

function DecisionRecord({ decision }: { decision: CommitteeDecision }) {
  if (!decision.approved_by && !decision.paused_by && !decision.rejected_by) return null
  return (
    <div className="mt-3 space-y-2">
      {decision.paused_by && (
        <div className="rounded-md bg-[var(--color-accent)]/10 p-3 text-xs">
          <p className="flex items-center gap-1.5 font-medium text-[var(--color-text)]">
            <PauseCircle className="size-3.5" />
            Pausada por {decision.paused_by} em {formatDateTime(decision.paused_at)}
          </p>
        </div>
      )}
      {decision.approved_by && (
        <div className="rounded-md bg-[var(--color-success)]/10 p-3 text-xs">
          <p className="flex items-center gap-1.5 font-medium text-[var(--color-text)]">
            <ShieldCheck className="size-3.5" />
            Aprovado manualmente por {decision.approved_by} em {formatDateTime(decision.approved_at)}
          </p>
          <p className="mt-1 text-[var(--color-text-muted)]">{decision.approval_justification}</p>
        </div>
      )}
      {decision.rejected_by && (
        <div className="rounded-md bg-[var(--color-danger)]/10 p-3 text-xs">
          <p className="flex items-center gap-1.5 font-medium text-[var(--color-text)]">
            <XCircle className="size-3.5" />
            Reprovado por {decision.rejected_by} em {formatDateTime(decision.rejected_at)}
          </p>
          <p className="mt-1 text-[var(--color-text-muted)]">{decision.rejection_justification}</p>
        </div>
      )}
    </div>
  )
}

function BusinessNotesEditor({ slug, demandId, businessNotes }: { slug: string; demandId: number; businessNotes: string | null }) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(businessNotes ?? "")
  const update = useUpdateBusinessNotes(slug, demandId)

  const startEditing = () => {
    setDraft(businessNotes ?? "")
    setEditing(true)
  }
  const save = () => update.mutate(draft, { onSuccess: () => setEditing(false) })

  if (!editing) {
    return (
      <div className="rounded-md border border-dashed border-[var(--color-border)] p-3 text-xs">
        <div className="flex items-start justify-between gap-2">
          <div>
            <p className="font-medium text-[var(--color-text)]">Observação de negócio</p>
            <p className="mt-1 whitespace-pre-wrap break-words text-[var(--color-text-muted)]">
              {businessNotes || "Nenhuma observação registrada."}
            </p>
          </div>
          <Button size="sm" variant="ghost" onClick={startEditing}>
            {businessNotes ? "Editar" : "Adicionar"}
          </Button>
        </div>
      </div>
    )
  }

  return (
    <div className="rounded-md border border-dashed border-[var(--color-accent)] p-3 text-xs">
      <p className="mb-1.5 font-medium text-[var(--color-text)]">Observação de negócio</p>
      <Textarea
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        rows={3}
        placeholder="Ex.: por regra de negócio, este apontamento cobre pessoa principal e relacionado."
      />
      {update.isError && <p className="mt-1 text-[var(--color-danger)]">{update.error?.message ?? "Falha ao salvar."}</p>}
      <div className="mt-2 flex gap-2">
        <Button size="sm" onClick={save} isLoading={update.isPending}>
          Salvar
        </Button>
        <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>
          Cancelar
        </Button>
      </div>
    </div>
  )
}

function CorrectionCard({ slug, demand, corrections }: { slug: string; demand: Demand; corrections: DemandRef[] }) {
  const navigate = useNavigate()
  const create = useCreateCorrection(slug, demand.id)
  const gitMode = demand.consult_repository
  const [headRef, setHeadRef] = useState("")
  const [baseRef, setBaseRef] = useState("")
  const [beforeCode, setBeforeCode] = useState("")
  const [afterCode, setAfterCode] = useState("")
  const [filePath, setFilePath] = useState("")
  const [note, setNote] = useState("")

  const baseRequired = !demand.analyzed_commit
  const canSubmit = gitMode
    ? headRef.trim() !== "" && (!baseRequired || baseRef.trim() !== "")
    : beforeCode.trim() !== "" && afterCode.trim() !== ""

  const submit = () =>
    create.mutate(
      gitMode
        ? { head_ref: headRef.trim(), base_ref: baseRef.trim() || undefined }
        : { before_code: beforeCode, after_code: afterCode, file_path: filePath.trim() || undefined, note: note.trim() || undefined },
      { onSuccess: (created) => navigate(`/p/${slug}/demands/${created.demand_id}`) },
    )

  return (
    <Card>
      <CardHeader
        title="Corrigir e reanalisar"
        subtitle="Cria uma nova demanda vinculada a esta, com o parecer acima como contexto. Esta demanda não é alterada."
        action={<GitBranch className="size-4 text-[var(--color-text-faint)]" />}
      />
      <CardBody className="space-y-3">
        {corrections.length > 0 && (
          <ul className="space-y-1.5">
            {corrections.map((c) => (
              <li key={c.id} className="flex items-center justify-between gap-3 text-sm">
                <Link to={`/p/${slug}/demands/${c.id}`} className="text-[var(--color-accent)] hover:underline">
                  #{c.id} — {c.title}
                </Link>
                <StatusBadge status={c.status} />
              </li>
            ))}
          </ul>
        )}
        {gitMode ? (
          <>
            <div>
              <Label>Branch ou commit corrigido</Label>
              <Input value={headRef} onChange={(e) => setHeadRef(e.target.value)} placeholder="ex.: feature-x" />
            </div>
            <div>
              <Label>
                {baseRequired
                  ? "Base de comparação (obrigatória: esta demanda não registra o commit analisado)"
                  : "Base de comparação (opcional; padrão: commit analisado nesta demanda)"}
              </Label>
              <Input value={baseRef} onChange={(e) => setBaseRef(e.target.value)} placeholder="ex.: main ou um commit" />
            </div>
          </>
        ) : (
          <>
            <div>
              <Label>Código analisado (antes)</Label>
              <Textarea value={beforeCode} onChange={(e) => setBeforeCode(e.target.value)} rows={5} />
            </div>
            <div>
              <Label>Código corrigido (depois)</Label>
              <Textarea value={afterCode} onChange={(e) => setAfterCode(e.target.value)} rows={5} />
            </div>
            <div>
              <Label>Caminho do arquivo (opcional)</Label>
              <Input value={filePath} onChange={(e) => setFilePath(e.target.value)} placeholder="Ex.: dbo/MinhaProcedure.sql" />
              <p className="mt-1 text-xs text-[var(--color-text-faint)]">
                Se deixar em branco, um nome é gerado automaticamente a partir do título da demanda.
              </p>
            </div>
            <div>
              <Label>Observação (opcional)</Label>
              <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} />
            </div>
          </>
        )}
        {create.isError && <p className="text-xs text-[var(--color-danger)]">{create.error?.message ?? "Falha ao criar a demanda de correção."}</p>}
        <Button size="sm" onClick={submit} disabled={!canSubmit} isLoading={create.isPending}>
          <GitBranch className="size-3.5" />
          Criar demanda de correção
        </Button>
      </CardBody>
    </Card>
  )
}

function RedoAnalysisBanner({ redo }: { redo: ReturnType<typeof useRedoAnalysis> }) {
  return (
    <Card className="border-[var(--color-danger)]">
      <CardBody className="flex flex-wrap items-center justify-between gap-3 py-3">
        <div className="flex items-start gap-2">
          <TriangleAlert className="mt-0.5 size-4 shrink-0 text-[var(--color-danger)]" />
          <p className="text-xs text-[var(--color-text)]">
            Uma ou mais chamadas de IA falharam nesta análise — o veredito abaixo pode não refletir uma revisão real.
            "Refazer análise" sempre chama <span className="font-medium">todos</span> os especialistas de novo
            desde o zero (não só os que falharam) — o resultado atual desta demanda será descartado.
          </p>
        </div>
        <Button size="sm" variant="danger" onClick={() => redo.mutate()} isLoading={redo.isPending}>
          <RefreshCw className="size-3.5" />
          Refazer análise (todos os especialistas)
        </Button>
        {redo.isError && <p className="w-full text-xs text-[var(--color-danger)]">{redo.error?.message ?? "Falha ao refazer a análise."}</p>}
      </CardBody>
    </Card>
  )
}

function BlockedInfoBanner({ executions }: { executions: SpecialistExecution[] }) {
  const reasons = executions.filter((e) => e.blocked && e.blocked_reason).map((e) => ({ key: e.specialist_key_snapshot, reason: e.blocked_reason! }))
  return (
    <Card className="border-[var(--color-warning)]">
      <CardBody className="space-y-2 py-3">
        <div className="flex items-start gap-2">
          <TriangleAlert className="mt-0.5 size-4 shrink-0 text-[var(--color-warning)]" />
          <p className="text-xs text-[var(--color-text)]">
            Nenhum trabalho real foi feito nesta demanda: o(s) especialista(s) não tiveram o que precisavam para
            avançar, então o Comitê nem foi convocado (não haveria nada para revisar). Esta demanda não está
            concluída — falta informação de quem a abriu.
          </p>
        </div>
        {reasons.length > 0 && (
          <ul className="ml-6 list-disc space-y-1 text-xs text-[var(--color-text-muted)]">
            {reasons.map(({ key, reason }) => (
              <li key={key}>
                <span className="font-medium text-[var(--color-text)]">{key}:</span> {reason}
              </li>
            ))}
          </ul>
        )}
      </CardBody>
    </Card>
  )
}

function EvidencePostErrorBanner({ error }: { error: string }) {
  return (
    <Card className="border-[var(--color-danger)]">
      <CardBody className="flex items-start gap-2 py-3">
        <TriangleAlert className="mt-0.5 size-4 shrink-0 text-[var(--color-danger)]" />
        <div className="space-y-1">
          <p className="text-xs font-medium text-[var(--color-text)]">
            A evidência desta demanda não chegou ao Azure DevOps.
          </p>
          <p className="text-xs text-[var(--color-text-muted)]">
            O parecer foi gerado normalmente e a demanda está concluída — só a postagem (anexo no
            requerimento, comentário e/ou conclusão da PR) falhou. Verifique a credencial do Azure DevOps
            em Configurações (botão "Testar conexão") antes de tentar de novo.
          </p>
          <p className="text-xs text-[var(--color-text-faint)]">Motivo: {error}</p>
        </div>
      </CardBody>
    </Card>
  )
}

export function DemandDetailPage() {
  const { activeSlug } = useProjectContext()
  const { demandId } = useParams<{ demandId: string }>()
  const { data: trace, isLoading } = useDemandTrace(activeSlug, Number(demandId))
  const { data: deployments } = useDeployments(activeSlug)
  const [deployDialogOpen, setDeployDialogOpen] = useState(false)
  const [activeDeploymentRunId, setActiveDeploymentRunId] = useState<number | null>(null)
  const reopen = useReopenDemand(activeSlug, Number(demandId))
  const redo = useRedoAnalysis(activeSlug, Number(demandId))

  if (isLoading) return <Spinner />
  if (!trace) return <EmptyState title="Demanda não encontrada" />

  // Real bug: filtering to action==="deploy" here meant the esteira's deployment dot never
  // reflected a revert at all — after clicking "Reverter", the dot kept showing the original
  // deploy's (now-stale) status forever, since a revert run was invisible to this lookup even
  // though it's the demand's real current deployment state. Taking the most recent run of either
  // action is what "what's actually happened to this demand's deployment" means.
  const latestRunForDemand = [...(deployments ?? [])]
    .filter((d) => d.demand_id === Number(demandId))
    .sort((a, b) => b.id - a.id)[0]
  const shownDeploymentRunId = activeDeploymentRunId ?? latestRunForDemand?.id ?? null

  const { demand, pipeline_run, stages, specialist_executions, committee_decisions, documents, learning_history, graph_facts } = trace
  const executionTime =
    pipeline_run?.started_at && pipeline_run?.finished_at
      ? formatDuration((new Date(pipeline_run.finished_at).getTime() - new Date(pipeline_run.started_at).getTime()) / 1000)
      : "n/a"
  const hasFailedExecution = specialist_executions.some((e) => e.status === "failed")
  const canRedo = demand.status !== "pending" && demand.status !== "running"

  return (
    <div className="space-y-5">
      {demand.status === "needs_more_info" && <BlockedInfoBanner executions={specialist_executions} />}
      {hasFailedExecution && canRedo && <RedoAnalysisBanner redo={redo} />}
      {demand.evidence_post_error && <EvidencePostErrorBanner error={demand.evidence_post_error} />}
      <Card>
        <CardHeader
          title={demand.title}
          subtitle={`Criada em ${formatDateTime(demand.created_at)} · Tempo de execução: ${executionTime}`}
          action={
            <div className="flex items-center gap-2">
              <StatusBadge status={demand.status} />
              {demand.status === "completed" && committee_decisions.length > 0 && (
                <Button size="sm" variant="danger" onClick={() => setDeployDialogOpen(true)}>
                  <Rocket className="size-3.5" />
                  Implantar
                </Button>
              )}
              {(demand.status === "completed" || demand.status === "rejected") && committee_decisions.length > 0 && (
                <Button size="sm" variant="secondary" onClick={() => reopen.mutate()} isLoading={reopen.isPending}>
                  <RotateCcw className="size-3.5" />
                  Reabrir análise
                </Button>
              )}
              {canRedo && committee_decisions.length > 0 && (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => redo.mutate()}
                  isLoading={redo.isPending}
                  title="Chama todos os especialistas de novo desde o zero (não só os que eventualmente falharam) — o resultado atual desta demanda será descartado."
                >
                  <RefreshCw className="size-3.5" />
                  Refazer análise (todos os especialistas)
                </Button>
              )}
            </div>
          }
        />
        <CardBody className="space-y-4">
          {trace.origin_demand && (
            <p className="flex items-center gap-1.5 text-xs text-[var(--color-text-muted)]">
              <GitBranch className="size-3.5" />
              Correção da demanda{" "}
              <Link to={`/p/${activeSlug}/demands/${trace.origin_demand.id}`} className="font-medium text-[var(--color-accent)] hover:underline">
                #{trace.origin_demand.id} — {trace.origin_demand.title}
              </Link>
            </p>
          )}
          {demand.origin_context && (
            <details className="rounded-md border border-[var(--color-border)] bg-[var(--color-bg)] px-3 py-2 text-xs">
              <summary className="cursor-pointer font-medium text-[var(--color-text)]">
                Contexto da correção (parecer anterior, não entra no roteamento)
              </summary>
              <p className="mt-2 whitespace-pre-wrap break-words text-[var(--color-text-muted)]">{demand.origin_context}</p>
            </details>
          )}
          <BusinessNotesEditor slug={activeSlug} demandId={demand.id} businessNotes={demand.business_notes} />
          {(() => {
            const { prose, diffText } = splitDescription(demand.description)
            return (
              <>
                {prose && <p className="whitespace-pre-wrap break-words text-sm text-[var(--color-text-muted)]">{prose}</p>}
                {diffText && (
                  <div className="max-h-[32rem] overflow-y-auto rounded-md">
                    <DiffView diffText={diffText} />
                  </div>
                )}
              </>
            )
          })()}
          <StageTimeline
            stages={stages}
            specialistExecutions={specialist_executions}
            slug={activeSlug}
            deployEligible={demand.status === "completed" && committee_decisions.length > 0}
            latestDeploymentRunId={shownDeploymentRunId}
            onOpenDeploy={() => setDeployDialogOpen(true)}
          />
        </CardBody>
      </Card>

      {committee_decisions.length > 0 && (
        <Card>
          <CardHeader title="Comitê Técnico" subtitle={`${committee_decisions.length} rodada(s)`} />
          <CardBody className="space-y-5">
            {committee_decisions.map((decision, i) => {
              const isLastRound = i === committee_decisions.length - 1
              return (
                <div key={decision.id} className="rounded-lg border border-[var(--color-border)] p-4">
                  <div className="mb-3 flex items-center justify-between">
                    <span className="text-xs font-medium text-[var(--color-text-muted)]">Rodada {decision.round_number}</span>
                    <VerdictBadge verdict={decision.consolidated_verdict} />
                  </div>
                  <p className="mb-3 text-sm">{decision.summary}</p>
                  <div className="space-y-2">
                    {decision.individual_verdicts.map((v) => (
                      <div key={v.specialist_key} className="flex items-start justify-between gap-3 rounded-md bg-[var(--color-bg)] px-3 py-2 text-xs">
                        <div>
                          <span className="font-medium">{v.specialist_key}</span>
                          <p className="mt-0.5 text-[var(--color-text-muted)]">{v.justification}</p>
                        </div>
                        <VerdictBadge verdict={v.status} />
                      </div>
                    ))}
                  </div>
                  <DecisionRecord decision={decision} />
                  {isLastRound && demand.status === "needs_human_review" && (
                    <DecisionActionsCard slug={activeSlug} demandId={demand.id} submittedBy={demand.submitted_by} />
                  )}
                  {isLastRound && demand.status === "paused" && <PausedCard slug={activeSlug} demandId={demand.id} />}
                </div>
              )
            })}
          </CardBody>
        </Card>
      )}

      {committee_decisions.length > 0 && CORRECTABLE_STATUSES.includes(demand.status) && (
        <CorrectionCard slug={activeSlug} demand={demand} corrections={trace.correction_demands} />
      )}

      {specialist_executions.length > 0 && (
        <Card>
          <CardHeader title="Execuções de especialistas" subtitle={`${specialist_executions.length} chamada(s)`} />
          <CardBody className="space-y-2">
            {specialist_executions.map((exec) => (
              <div key={exec.id} className="flex items-center justify-between rounded-md border border-[var(--color-border)] px-3 py-2 text-xs">
                <div className="flex items-center gap-2">
                  <span className="font-medium">{exec.specialist_key_snapshot}</span>
                  <span className="text-[var(--color-text-faint)]">({t.specialistRole(exec.specialist_role_snapshot)})</span>
                </div>
                <div className="flex items-center gap-3 text-[var(--color-text-muted)]">
                  <span>{exec.model_used}</span>
                  {exec.confidence !== null && <span>conf. {Math.round(exec.confidence * 100)}%</span>}
                  <StatusBadge status={exec.status} />
                </div>
              </div>
            ))}
          </CardBody>
        </Card>
      )}

      <div className="grid gap-5 md:grid-cols-2">
        <Card>
          <CardHeader title="Documentos gerados" action={<FileText className="size-4 text-[var(--color-text-faint)]" />} />
          <CardBody>
            {documents.length === 0 ? (
              <p className="text-xs text-[var(--color-text-muted)]">Nenhum documento ainda.</p>
            ) : (
              <ul className="space-y-1.5">
                {documents.map((doc) => (
                  <li key={doc.id} className="flex items-center justify-between text-sm">
                    <span>{doc.title}</span>
                    <span className="flex gap-2 text-xs">
                      {Object.keys(doc.rendered_formats).map((format) => (
                        <a
                          key={format}
                          href={documentDownloadUrl(activeSlug, doc.id, format)}
                          className="text-[var(--color-accent)] hover:underline"
                        >
                          {format}
                        </a>
                      ))}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </CardBody>
        </Card>

        <Card>
          <CardHeader title="Aprendizado & memória" action={<Network className="size-4 text-[var(--color-text-faint)]" />} />
          <CardBody className="space-y-3">
            {learning_history.length === 0 && graph_facts.length === 0 ? (
              <p className="text-xs text-[var(--color-text-muted)]">Nada registrado ainda.</p>
            ) : (
              <>
                {learning_history.slice(0, 5).map((entry) => (
                  <div key={entry.id} className="flex items-center gap-2 text-xs">
                    <GraduationCap className="size-3.5 text-[var(--color-text-faint)]" />
                    <span>{entry.theme}</span>
                  </div>
                ))}
                {graph_facts.slice(0, 5).map((fact, i) => (
                  <p key={i} className="text-xs text-[var(--color-text-muted)]">
                    <span className="font-medium text-[var(--color-text)]">{fact.source_name}</span> {fact.relation}{" "}
                    <span className="font-medium text-[var(--color-text)]">{fact.target_name}</span>
                  </p>
                ))}
              </>
            )}
          </CardBody>
        </Card>
      </div>

      {demand.status === "completed" && (
        <Link
          to={`/p/${activeSlug}/demands/${demand.id}/mentor-review`}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--color-accent)] hover:underline"
        >
          <GraduationCap className="size-3.5" />
          Ver revisão do Modo Mentor (se disponível)
        </Link>
      )}

      <DeployDialog
        open={deployDialogOpen}
        onClose={() => setDeployDialogOpen(false)}
        slug={activeSlug}
        demandId={demand.id}
        onStarted={(runId) => {
          setActiveDeploymentRunId(runId)
          setDeployDialogOpen(false)
        }}
      />
    </div>
  )
}
