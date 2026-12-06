import { useState } from "react"
import { ScrollText, Search } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useDecisions } from "../lib/api/queries"
import { Card, CardHeader } from "../components/ui/Card"
import { EmptyState } from "../components/ui/EmptyState"
import { Spinner } from "../components/ui/Spinner"
import { Input } from "../components/ui/Field"
import { formatDateTime } from "../lib/utils"

export function DecisionsPage() {
  const { activeSlug } = useProjectContext()
  const [q, setQ] = useState("")
  const { data: records, isLoading } = useDecisions(activeSlug, { q })

  return (
    <Card>
      <CardHeader
        title="Trilha de decisão"
        subtitle="Linguagem simples, para um auditor não-técnico. Nunca prompt bruto ou JSON."
        action={
          <div className="relative">
            <Search className="absolute top-2.5 left-2.5 size-3.5 text-[var(--color-text-faint)]" />
            <Input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Buscar..."
              className="w-56 pl-8"
            />
          </div>
        }
      />
      {isLoading ? (
        <Spinner />
      ) : !records || records.length === 0 ? (
        <EmptyState icon={ScrollText} title="Nenhuma decisão registrada ainda" />
      ) : (
        <div className="divide-y divide-[var(--color-border)]">
          {records.map((record, i) => (
            <div key={i} className="px-5 py-4">
              <div className="mb-1 flex items-center justify-between">
                <span className="text-sm font-medium">{record.demand_title}</span>
                <span className="text-xs text-[var(--color-text-faint)]">{formatDateTime(record.decided_at)}</span>
              </div>
              <p className="text-xs text-[var(--color-text-muted)]">
                {record.specialist_role} · {record.decision_type === "committee_verdict" ? "Veredito do Comitê" : "Análise"}
                {record.outcome ? ` · ${record.outcome}` : ""}
              </p>
              <p className="mt-1.5 text-sm">{record.summary}</p>
            </div>
          ))}
        </div>
      )}
    </Card>
  )
}
