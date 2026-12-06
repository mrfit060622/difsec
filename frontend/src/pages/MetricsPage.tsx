import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import { CheckCircle2, Clock, DollarSign, Percent } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useMetrics } from "../lib/api/queries"
import { Card, CardBody, CardHeader } from "../components/ui/Card"
import { StatCard } from "../components/ui/StatCard"
import { Spinner } from "../components/ui/Spinner"
import { EmptyState } from "../components/ui/EmptyState"
import { formatCurrencyUsd, formatDuration, formatPercent } from "../lib/utils"
import { t } from "../lib/i18n/labels"

function toChartData(record: Record<string, number>) {
  return Object.entries(record).map(([name, value]) => ({ name, value }))
}

export function MetricsPage() {
  const { activeSlug } = useProjectContext()
  const { data: metrics, isLoading } = useMetrics(activeSlug)

  if (isLoading) return <Spinner />
  if (!metrics) return <EmptyState title="Projeto não encontrado" />

  const costBySpecialist = toChartData(metrics.cost_by_specialist_usd)
  const costByMonth = toChartData(metrics.cost_by_month_usd)
  const coverage = metrics.priced_call_count + metrics.unpriced_call_count

  return (
    <div className="space-y-5">
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Custo total estimado" value={formatCurrencyUsd(metrics.total_cost_usd)} icon={DollarSign} tone="accent" />
        <StatCard
          label="Taxa de cache hit"
          value={formatPercent(metrics.cache_hit_rate)}
          icon={Percent}
          hint="Prompt caching (ADR-0018)"
        />
        <StatCard
          label="Aprovação Comitê (1ª rodada)"
          value={formatPercent(metrics.committee_first_round_approval_rate)}
          icon={CheckCircle2}
          hint={`${metrics.committee_first_round_total} rodada(s)`}
        />
        <StatCard label="Duração média do pipeline" value={formatDuration(metrics.average_pipeline_seconds)} icon={Clock} />
      </div>

      {coverage > 0 && metrics.unpriced_call_count > 0 && (
        <p className="text-xs text-[var(--color-text-faint)]">
          {metrics.unpriced_call_count} de {coverage} chamada(s) sem preço configurado em model_pricing.yaml, custo total
          parcial, não completo.
        </p>
      )}

      <div className="grid gap-5 lg:grid-cols-2">
        <Card>
          <CardHeader title="Custo por especialista" />
          <CardBody>
            {costBySpecialist.length === 0 ? (
              <p className="text-xs text-[var(--color-text-muted)]">Sem dados de custo ainda.</p>
            ) : (
              <ResponsiveContainer width="100%" height={260}>
                <BarChart data={costBySpecialist} layout="vertical" margin={{ left: 24 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--color-border)" horizontal={false} />
                  <XAxis type="number" tickFormatter={(v) => formatCurrencyUsd(v)} tick={{ fontSize: 11 }} />
                  <YAxis type="category" dataKey="name" width={120} tick={{ fontSize: 11 }} />
                  <Tooltip formatter={(v) => formatCurrencyUsd(Number(v))} />
                  <Bar dataKey="value" fill="var(--color-accent)" radius={4} />
                </BarChart>
              </ResponsiveContainer>
            )}
          </CardBody>
        </Card>

        <Card>
          <CardHeader title="Custo por mês" />
          <CardBody>
            {costByMonth.length === 0 ? (
              <p className="text-xs text-[var(--color-text-muted)]">Sem dados de custo ainda.</p>
            ) : (
              <ResponsiveContainer width="100%" height={260}>
                <BarChart data={costByMonth}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--color-border)" />
                  <XAxis dataKey="name" tick={{ fontSize: 11 }} />
                  <YAxis tickFormatter={(v) => formatCurrencyUsd(v)} tick={{ fontSize: 11 }} />
                  <Tooltip formatter={(v) => formatCurrencyUsd(Number(v))} />
                  <Bar dataKey="value" fill="var(--color-info)" radius={4} />
                </BarChart>
              </ResponsiveContainer>
            )}
          </CardBody>
        </Card>
      </div>

      <Card>
        <CardHeader title="Demandas por status" />
        <CardBody className="flex flex-wrap gap-3">
          {Object.entries(metrics.demand_counts_by_status).map(([status, count]) => (
            <div key={status} className="rounded-lg border border-[var(--color-border)] px-4 py-2 text-sm">
              <span className="font-semibold">{count}</span> <span className="text-[var(--color-text-muted)]">{t.status(status)}</span>
            </div>
          ))}
        </CardBody>
      </Card>
    </div>
  )
}
