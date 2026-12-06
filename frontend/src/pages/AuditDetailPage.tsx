import { useParams } from "react-router-dom"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useAuditDetail } from "../lib/api/queries"
import { Card, CardBody, CardHeader } from "../components/ui/Card"
import { SeverityBadge, StatusBadge } from "../components/ui/Badge"
import { Spinner } from "../components/ui/Spinner"
import { EmptyState } from "../components/ui/EmptyState"
import { StatCard } from "../components/ui/StatCard"
import { DollarSign, TrendingDown } from "lucide-react"
import { formatCurrencyUsd } from "../lib/utils"
import { t } from "../lib/i18n/labels"

export function AuditDetailPage() {
  const { activeSlug } = useProjectContext()
  const { runId } = useParams<{ runId: string }>()
  const { data, isLoading } = useAuditDetail(activeSlug, Number(runId))

  if (isLoading) return <Spinner />
  if (!data) return <EmptyState title="Auditoria não encontrada" />

  const { run, findings, cost_summary } = data
  const severityRank: Record<string, number> = { critical: 0, high: 1, medium: 2, low: 3 }
  const sortedFindings = [...findings].sort((a, b) => severityRank[a.severity] - severityRank[b.severity])

  return (
    <div className="space-y-5">
      <Card>
        <CardHeader title={`Auditoria #${run.id}`} action={<StatusBadge status={run.status} />} />
        {run.error && (
          <CardBody>
            <p className="text-xs text-[var(--color-danger)]">{run.error}</p>
          </CardBody>
        )}
      </Card>

      {cost_summary && (
        <div className="grid gap-4 sm:grid-cols-3">
          <StatCard label="Custo real" value={formatCurrencyUsd(cost_summary.actual_cost_usd)} icon={DollarSign} tone="accent" />
          <StatCard
            label="Custo potencial via Batch"
            value={formatCurrencyUsd(cost_summary.potential_batch_cost_usd)}
            icon={DollarSign}
          />
          <StatCard
            label="Economia perdida (sem batch)"
            value={formatCurrencyUsd(cost_summary.missed_batch_savings_usd)}
            icon={TrendingDown}
            tone="accent"
          />
        </div>
      )}

      <Card>
        <CardHeader title="Achados" subtitle={`${findings.length} achado(s), ordenados por severidade`} />
        {sortedFindings.length === 0 ? (
          <CardBody>
            <p className="text-xs text-[var(--color-text-muted)]">Nenhum achado nesta rodada.</p>
          </CardBody>
        ) : (
          <CardBody className="space-y-3">
            {sortedFindings.map((finding) => (
              <div key={finding.id} className="rounded-lg border border-[var(--color-border)] p-4">
                <div className="mb-2 flex flex-wrap items-center gap-2">
                  <SeverityBadge severity={finding.severity} />
                  <span className="text-xs text-[var(--color-text-faint)]">{t.category(finding.category)}</span>
                  <span className="text-xs text-[var(--color-text-faint)]">· {finding.specialist_key}</span>
                </div>
                <p className="text-xs font-mono text-[var(--color-text-muted)]">{finding.location}</p>
                <p className="mt-1.5 text-sm">{finding.description}</p>
                <p className="mt-1.5 text-sm text-[var(--color-text-muted)]">
                  <span className="font-medium text-[var(--color-text)]">Recomendação: </span>
                  {finding.recommendation}
                </p>
              </div>
            ))}
          </CardBody>
        )}
      </Card>
    </div>
  )
}
