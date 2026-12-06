import { useNavigate } from "react-router-dom"
import { Rocket, RotateCcw } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useDeployments } from "../lib/api/queries"
import { Card, CardHeader } from "../components/ui/Card"
import { DataTable, type Column } from "../components/ui/DataTable"
import { StatusBadge } from "../components/ui/Badge"
import { EmptyState } from "../components/ui/EmptyState"
import { Spinner } from "../components/ui/Spinner"
import { formatDateTime } from "../lib/utils"
import type { DeploymentRun } from "../lib/api/types"

function StepsSummary({ run }: { run: DeploymentRun }) {
  if (run.steps.length === 0) return <span className="text-[var(--color-text-faint)]">-</span>
  const ok = run.steps.filter((s) => s.status === "completed").length
  return (
    <span className="text-xs text-[var(--color-text-muted)]">
      {ok}/{run.steps.length} passo(s) concluído(s)
    </span>
  )
}

export function DeploymentsPage() {
  const { activeSlug } = useProjectContext()
  const { data: runs, isLoading } = useDeployments(activeSlug)
  const navigate = useNavigate()

  const columns: Column<DeploymentRun>[] = [
    { header: "Quando", render: (r) => formatDateTime(r.started_at ?? r.created_at), className: "text-[var(--color-text-muted)]" },
    {
      header: "Ação",
      render: (r) => (
        <span className="inline-flex items-center gap-1.5 text-xs">
          {r.action === "revert" ? <RotateCcw className="size-3.5" /> : <Rocket className="size-3.5" />}
          {r.action === "revert" ? "Reversão" : "Implantação"}
        </span>
      ),
    },
    { header: "Status", render: (r) => <StatusBadge status={r.status} /> },
    { header: "Passos", render: (r) => <StepsSummary run={r} /> },
    {
      header: "Revertida",
      render: (r) => (r.reverted_by_run_id ? <span className="text-xs text-[var(--color-text-faint)]">sim (#{r.reverted_by_run_id})</span> : "-"),
    },
    {
      header: "Demanda",
      render: (r) => (
        <button
          className="text-[var(--color-accent)] hover:underline"
          onClick={(e) => {
            e.stopPropagation()
            navigate(`/p/${activeSlug}/demands/${r.demand_id}`)
          }}
        >
          #{r.demand_id}
        </button>
      ),
    },
  ]

  return (
    <Card>
      <CardHeader
        title="Implantações"
        subtitle="Todo deploy/reversão já disparado neste projeto, de qualquer demanda. O detalhe completo (passos, log, reverter) fica na própria demanda."
      />
      {isLoading ? (
        <Spinner />
      ) : !runs || runs.length === 0 ? (
        <EmptyState icon={Rocket} title="Nenhuma implantação registrada ainda" />
      ) : (
        <DataTable
          columns={columns}
          rows={[...runs].sort((a, b) => b.id - a.id)}
          rowKey={(r) => r.id}
          onRowClick={(r) => navigate(`/p/${activeSlug}/demands/${r.demand_id}`)}
        />
      )}
    </Card>
  )
}
