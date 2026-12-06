import { useState } from "react"
import { Check, Loader2, RotateCcw, X, Clock } from "lucide-react"
import { Card, CardBody, CardHeader } from "../ui/Card"
import { Badge } from "../ui/Badge"
import { Button } from "../ui/Button"
import { useDeploymentDetail, useRevertDeployment } from "../../lib/api/queries"
import { formatDateTime } from "../../lib/utils"
import { t } from "../../lib/i18n/labels"

function StepIcon({ status }: { status: string }) {
  if (status === "completed") return <Check className="size-3.5 text-[var(--color-success)]" />
  if (status === "running") return <Loader2 className="size-3.5 animate-spin text-[var(--color-info)]" />
  if (status === "failed") return <X className="size-3.5 text-[var(--color-danger)]" />
  return <Clock className="size-3.5 text-[var(--color-text-faint)]" />
}

export function DeploymentStatusCard({ slug, deploymentRunId }: { slug: string; deploymentRunId: number }) {
  const { data: run } = useDeploymentDetail(slug, deploymentRunId)
  const revert = useRevertDeployment(slug)
  // Real bug: this used to only track a revert started in *this* browser session (local state,
  // reset on reload) — a revert that already happened (or was started, then the page reloaded)
  // was completely invisible: `run.reverted_by_run_id` already carries that answer from the
  // backend, it just was never read. Falling back to it means the nested revert card below shows
  // up correctly regardless of when or where the revert was triggered.
  const [justStartedRevertRunId, setJustStartedRevertRunId] = useState<number | null>(null)
  const revertRunId = justStartedRevertRunId ?? run?.reverted_by_run_id ?? null
  const revertRun = useDeploymentDetail(slug, revertRunId).data

  if (!run) return null

  const canRevert = run.action === "deploy" && run.status !== "pending" && run.status !== "running" && !run.reverted_by_run_id && Object.keys(run.backup_refs).length > 0

  const handleRevert = async () => {
    const result = await revert.mutateAsync(run.id)
    setJustStartedRevertRunId(result.deployment_run_id)
  }

  return (
    <Card>
      <CardHeader
        title={run.action === "revert" ? "Reversão da implantação" : "Implantação"}
        subtitle={run.started_at ? `Iniciada em ${formatDateTime(run.started_at)}` : "Aguardando início"}
        action={
          <div className="flex items-center gap-2">
            <Badge tone={run.status === "completed" ? "success" : run.status === "failed" ? "danger" : "info"}>
              {t.status(run.status)}
            </Badge>
            {canRevert && (
              <Button size="sm" variant="secondary" onClick={handleRevert} isLoading={revert.isPending}>
                <RotateCcw className="size-3.5" />
                Reverter
              </Button>
            )}
          </div>
        }
      />
      <CardBody className="space-y-2">
        {run.steps.map((step) => (
          <div key={step.name} className="flex items-start gap-2.5 rounded-md border border-[var(--color-border)] px-3 py-2 text-sm">
            <StepIcon status={step.status} />
            <div className="min-w-0 flex-1">
              <p className="font-medium">{step.name}</p>
              {step.error ? (
                <p className="text-xs text-[var(--color-danger)]">{step.error}</p>
              ) : step.detail ? (
                <p className="truncate text-xs text-[var(--color-text-muted)]">{step.detail}</p>
              ) : null}
            </div>
          </div>
        ))}
        {run.error && <p className="text-xs text-[var(--color-danger)]">{run.error}</p>}
      </CardBody>
      {revertRunId && revertRun && (
        <div className="border-t border-[var(--color-border)] p-4">
          <DeploymentStatusCard slug={slug} deploymentRunId={revertRunId} />
        </div>
      )}
    </Card>
  )
}
