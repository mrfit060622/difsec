import { useNavigate } from "react-router-dom"
import { ShieldCheck } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useAudits, useStartAudit } from "../lib/api/queries"
import { Card, CardHeader } from "../components/ui/Card"
import { DataTable, type Column } from "../components/ui/DataTable"
import { StatusBadge } from "../components/ui/Badge"
import { EmptyState } from "../components/ui/EmptyState"
import { Spinner } from "../components/ui/Spinner"
import { Button } from "../components/ui/Button"
import { formatDateTime, formatDuration } from "../lib/utils"
import type { AuditRun } from "../lib/api/types"

export function AuditsListPage() {
  const { activeSlug } = useProjectContext()
  const { data: audits, isLoading } = useAudits(activeSlug)
  const startAudit = useStartAudit(activeSlug)
  const navigate = useNavigate()

  const columns: Column<AuditRun>[] = [
    { header: "Auditoria", render: (r) => `#${r.id}` },
    { header: "Status", render: (r) => <StatusBadge status={r.status} /> },
    { header: "Início", render: (r) => formatDateTime(r.started_at), className: "text-[var(--color-text-muted)]" },
    {
      header: "Duração",
      render: (r) =>
        r.started_at && r.finished_at
          ? formatDuration((new Date(r.finished_at).getTime() - new Date(r.started_at).getTime()) / 1000)
          : "-",
      className: "text-[var(--color-text-muted)]",
    },
  ]

  const handleStart = async () => {
    const result = await startAudit.mutateAsync()
    navigate(`/p/${activeSlug}/audits/${result.audit_run_id}`)
  }

  return (
    <Card>
      <CardHeader
        title="Auditorias proativas"
        subtitle="Varre o repositório inteiro: segurança, arquitetura, qualidade, performance, consistência. Nunca altera código."
        action={
          <Button size="sm" onClick={handleStart} isLoading={startAudit.isPending}>
            Rodar auditoria
          </Button>
        }
      />
      {isLoading ? (
        <Spinner />
      ) : !audits || audits.length === 0 ? (
        <EmptyState icon={ShieldCheck} title="Nenhuma auditoria rodada ainda" />
      ) : (
        <DataTable
          columns={columns}
          rows={[...audits].reverse()}
          rowKey={(r) => r.id}
          onRowClick={(r) => navigate(`/p/${activeSlug}/audits/${r.id}`)}
        />
      )}
    </Card>
  )
}
