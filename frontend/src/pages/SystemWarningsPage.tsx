import { useNavigate } from "react-router-dom"
import { TriangleAlert } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useSystemWarnings } from "../lib/api/queries"
import { Card, CardHeader } from "../components/ui/Card"
import { DataTable, type Column } from "../components/ui/DataTable"
import { EmptyState } from "../components/ui/EmptyState"
import { Spinner } from "../components/ui/Spinner"
import { formatDateTime } from "../lib/utils"
import type { SystemWarningEntry } from "../lib/api/types"

export function SystemWarningsPage() {
  const { activeSlug } = useProjectContext()
  const { data: warnings, isLoading } = useSystemWarnings()
  const navigate = useNavigate()

  const columns: Column<SystemWarningEntry>[] = [
    { header: "Quando", render: (r) => formatDateTime(r.created_at), className: "text-[var(--color-text-muted)]" },
    { header: "Origem", render: (r) => <code className="text-xs">{r.source}</code> },
    { header: "Mensagem", render: (r) => <span className="text-xs">{r.message}</span> },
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
        title="Avisos do sistema"
        subtitle="Falhas não-fatais que o sistema absorveu de propósito (uma dependência não essencial nunca bloqueia a operação real) — aqui ficam visíveis sem precisar ler o log do servidor. Nem toda falha não-fatal aparece aqui: as que já têm um registro mais específico (uma execução de especialista marcada como falha, o erro de postagem de evidência de uma demanda) não são duplicadas."
      />
      {isLoading ? (
        <Spinner />
      ) : !warnings || warnings.length === 0 ? (
        <EmptyState icon={TriangleAlert} title="Nenhum aviso registrado" />
      ) : (
        <DataTable columns={columns} rows={warnings} rowKey={(r) => r.id} />
      )}
    </Card>
  )
}
