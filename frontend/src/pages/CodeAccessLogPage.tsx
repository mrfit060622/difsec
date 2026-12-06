import { useNavigate } from "react-router-dom"
import { ScrollText } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useCodeAccessLog } from "../lib/api/queries"
import { Card, CardHeader } from "../components/ui/Card"
import { DataTable, type Column } from "../components/ui/DataTable"
import { Badge } from "../components/ui/Badge"
import { EmptyState } from "../components/ui/EmptyState"
import { Spinner } from "../components/ui/Spinner"
import { formatDateTime } from "../lib/utils"
import { t } from "../lib/i18n/labels"
import type { CodeAccessLogEntry } from "../lib/api/types"

export function CodeAccessLogPage() {
  const { activeSlug } = useProjectContext()
  const { data: log, isLoading } = useCodeAccessLog(activeSlug)
  const navigate = useNavigate()

  const columns: Column<CodeAccessLogEntry>[] = [
    { header: "Quando", render: (r) => formatDateTime(r.created_at), className: "text-[var(--color-text-muted)]" },
    { header: "Origem", render: (r) => <Badge>{t.codeAccessSource(r.source)}</Badge> },
    { header: "Repositório", render: (r) => r.repository_path ?? "-", className: "text-[var(--color-text-muted)]" },
    { header: "Arquivos", render: (r) => r.files_touched_count },
    { header: "Detalhe", render: (r) => r.detail ?? "-", className: "text-[var(--color-text-muted)]" },
    {
      header: "Demanda",
      render: (r) =>
        r.demand_id ? (
          <button
            className="text-[var(--color-accent)] hover:underline"
            onClick={(e) => {
              e.stopPropagation()
              navigate(`/p/${activeSlug}/demands/${r.demand_id}`)
            }}
          >
            #{r.demand_id}
          </button>
        ) : (
          "-"
        ),
    },
  ]

  return (
    <Card>
      <CardHeader
        title="Log de acesso ao código"
        subtitle="Toda pesquisa em código-fonte já realizada (Contexto dos especialistas, revisão via git diff, Auditoria e Scanner de segredos), para rastreabilidade."
      />
      {isLoading ? (
        <Spinner />
      ) : !log || log.length === 0 ? (
        <EmptyState icon={ScrollText} title="Nenhuma pesquisa em código registrada ainda" />
      ) : (
        <DataTable columns={columns} rows={log} rowKey={(r) => r.id} />
      )}
    </Card>
  )
}
