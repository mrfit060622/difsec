import { GraduationCap } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useSkillSummary } from "../lib/api/queries"
import { Card, CardHeader } from "../components/ui/Card"
import { DataTable, type Column } from "../components/ui/DataTable"
import { Badge } from "../components/ui/Badge"
import { EmptyState } from "../components/ui/EmptyState"
import { Spinner } from "../components/ui/Spinner"
import { formatDateTime } from "../lib/utils"
import type { SkillSummary } from "../lib/api/types"

const LEVEL_LABELS: Record<string, string> = {
  iniciante: "Iniciante",
  intermediario: "Intermediário",
  avancado: "Avançado",
}

export function SkillsPage() {
  const { activeSlug } = useProjectContext()
  const { data: summary, isLoading } = useSkillSummary(activeSlug)

  const columns: Column<SkillSummary>[] = [
    { header: "Analista", render: (r) => r.analyst },
    { header: "Nível mais recente", render: (r) => (r.latest_level ? LEVEL_LABELS[r.latest_level] ?? r.latest_level : "-") },
    { header: "Provas respondidas", render: (r) => r.total_answered },
    {
      header: "Acerto",
      render: (r) =>
        r.accuracy === null ? (
          "-"
        ) : (
          <Badge tone={r.accuracy >= 0.7 ? "success" : r.accuracy >= 0.4 ? "warning" : "danger"}>{Math.round(r.accuracy * 100)}%</Badge>
        ),
    },
    { header: "Última prova", render: (r) => formatDateTime(r.latest_answered_at), className: "text-[var(--color-text-muted)]" },
  ]

  return (
    <Card>
      <CardHeader
        title="Skills"
        subtitle="Evolução de cada analista conforme as provas do Modo Mentor são respondidas. Nunca bloqueia nada, só acompanha."
      />
      {isLoading ? (
        <Spinner />
      ) : !summary || summary.length === 0 ? (
        <EmptyState
          icon={GraduationCap}
          title="Nenhuma prova respondida ainda"
          description="Defina seu perfil no topo da tela e responda um quiz do Modo Mentor para aparecer aqui."
        />
      ) : (
        <DataTable columns={columns} rows={summary} rowKey={(r) => r.analyst} />
      )}
    </Card>
  )
}
