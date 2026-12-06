import { Users } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useSpecialists } from "../lib/api/queries"
import { Card, CardHeader } from "../components/ui/Card"
import { Badge } from "../components/ui/Badge"
import { DataTable, type Column } from "../components/ui/DataTable"
import { EmptyState } from "../components/ui/EmptyState"
import { Spinner } from "../components/ui/Spinner"
import { t } from "../lib/i18n/labels"
import type { SpecialistDefinition } from "../lib/api/types"

const tierTone = { economy: "neutral", standard: "info", premium: "accent" } as const

export function SpecialistsPage() {
  const { activeSlug } = useProjectContext()
  const { data: specialists, isLoading } = useSpecialists(activeSlug)

  const columns: Column<SpecialistDefinition>[] = [
    { header: "Especialista", render: (s) => <span className="font-medium">{s.role}</span> },
    { header: "Identificador", render: (s) => <code className="text-xs">{s.key}</code>, className: "text-[var(--color-text-muted)]" },
    { header: "Nível", render: (s) => <Badge tone={tierTone[s.model_tier]}>{t.modelTier(s.model_tier)}</Badge> },
    {
      header: "Comitê",
      render: (s) =>
        s.always_include_in_committee_for.length > 0 ? (
          <span className="text-xs text-[var(--color-text-muted)]">Sempre: {s.always_include_in_committee_for.join(", ")}</span>
        ) : s.is_committee_eligible ? (
          <span className="text-xs text-[var(--color-text-muted)]">Por roteamento</span>
        ) : (
          <span className="text-xs text-[var(--color-text-faint)]">Não elegível</span>
        ),
    },
  ]

  return (
    <Card>
      <CardHeader title="Especialistas" subtitle="Roster de personas de IA, dado do projeto, não código." />
      {isLoading ? (
        <Spinner />
      ) : !specialists || specialists.length === 0 ? (
        <EmptyState icon={Users} title="Nenhum especialista seedado" description="Rode scripts/seed_project.py para este projeto." />
      ) : (
        <DataTable columns={columns} rows={specialists} rowKey={(s) => s.id} />
      )}
    </Card>
  )
}
