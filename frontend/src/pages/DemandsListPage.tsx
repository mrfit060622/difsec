import { useNavigate } from "react-router-dom"
import { FileSearch } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useDemands } from "../lib/api/queries"
import { Card, CardHeader } from "../components/ui/Card"
import { DataTable, type Column } from "../components/ui/DataTable"
import { StatusBadge } from "../components/ui/Badge"
import { EmptyState } from "../components/ui/EmptyState"
import { Spinner } from "../components/ui/Spinner"
import { formatRelative } from "../lib/utils"
import type { Demand } from "../lib/api/types"

export function DemandsListPage() {
  const { activeSlug } = useProjectContext()
  const { data: demands, isLoading } = useDemands(activeSlug)
  const navigate = useNavigate()

  const columns: Column<Demand>[] = [
    { header: "Título", render: (d) => <span className="font-medium">{d.title}</span> },
    { header: "Status", render: (d) => <StatusBadge status={d.status} /> },
    { header: "Submetido por", render: (d) => d.submitted_by ?? "-", className: "text-[var(--color-text-muted)]" },
    { header: "Criado", render: (d) => formatRelative(d.created_at), className: "text-[var(--color-text-muted)]" },
  ]

  return (
    <Card>
      <CardHeader title="Demandas" subtitle={`Pipeline: recepção → roteamento → especialistas → comitê → documentação`} />
      {isLoading ? (
        <Spinner />
      ) : !demands || demands.length === 0 ? (
        <EmptyState icon={FileSearch} title="Nenhuma demanda ainda" description="Clique em “Nova demanda” para descrever uma tarefa em texto livre." />
      ) : (
        <DataTable
          columns={columns}
          rows={[...demands].reverse()}
          rowKey={(d) => d.id}
          onRowClick={(d) => navigate(`/p/${activeSlug}/demands/${d.id}`)}
        />
      )}
    </Card>
  )
}
