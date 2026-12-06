import { useState } from "react"
import { GraduationCap, Search } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useLearningHistory } from "../lib/api/queries"
import { Card, CardHeader } from "../components/ui/Card"
import { EmptyState } from "../components/ui/EmptyState"
import { Spinner } from "../components/ui/Spinner"
import { Input } from "../components/ui/Field"
import { Badge } from "../components/ui/Badge"
import { formatDateTime } from "../lib/utils"
import { t } from "../lib/i18n/labels"

export function LearningPage() {
  const { activeSlug } = useProjectContext()
  const [q, setQ] = useState("")
  const { data: entries, isLoading } = useLearningHistory(activeSlug, q)

  return (
    <Card>
      <CardHeader
        title="Histórico de aprendizado"
        subtitle="Temas estudados pelo Mentor Técnico ao longo do projeto."
        action={
          <div className="relative">
            <Search className="absolute top-2.5 left-2.5 size-3.5 text-[var(--color-text-faint)]" />
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Buscar tema..." className="w-56 pl-8" />
          </div>
        }
      />
      {isLoading ? (
        <Spinner />
      ) : !entries || entries.length === 0 ? (
        <EmptyState icon={GraduationCap} title="Nenhum tema registrado ainda" />
      ) : (
        <div className="divide-y divide-[var(--color-border)]">
          {entries.map((entry) => (
            <div key={entry.id} className="flex items-center justify-between px-5 py-3">
              <div>
                <p className="text-sm font-medium">{entry.theme}</p>
                <p className="text-xs text-[var(--color-text-faint)]">{t.selectionCriterion(entry.selection_criterion)}</p>
              </div>
              <div className="flex items-center gap-2">
                <Badge tone="neutral">Nível {entry.level}</Badge>
                <span className="text-xs text-[var(--color-text-faint)]">{formatDateTime(entry.date)}</span>
              </div>
            </div>
          ))}
        </div>
      )}
    </Card>
  )
}
