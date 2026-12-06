import { useNavigate } from "react-router-dom"
import { KeyRound } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useSecretScans, useStartSecretScan } from "../lib/api/queries"
import { Card, CardHeader } from "../components/ui/Card"
import { DataTable, type Column } from "../components/ui/DataTable"
import { Badge, StatusBadge } from "../components/ui/Badge"
import { EmptyState } from "../components/ui/EmptyState"
import { Spinner } from "../components/ui/Spinner"
import { Button } from "../components/ui/Button"
import { formatDateTime, formatDuration } from "../lib/utils"
import type { SecretScanRun } from "../lib/api/types"

export function SecretScansListPage() {
  const { activeSlug } = useProjectContext()
  const { data: scans, isLoading } = useSecretScans(activeSlug)
  const startScan = useStartSecretScan(activeSlug)
  const navigate = useNavigate()

  const columns: Column<SecretScanRun>[] = [
    { header: "Scan", render: (r) => `#${r.id}` },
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
    {
      header: "Segredos encontrados",
      render: (r) => (r.findings_count > 0 ? <Badge tone="danger">{r.findings_count}</Badge> : <Badge tone="success">0</Badge>),
    },
  ]

  const handleStart = async () => {
    const result = await startScan.mutateAsync()
    navigate(`/p/${activeSlug}/secret-scans/${result.scan_run_id}`)
  }

  return (
    <Card>
      <CardHeader
        title="Scanner de segredos"
        subtitle="Varre o repositório inteiro por credenciais, chaves e tokens hardcoded. Sem chamada de IA, sem custo, roda em segundos. Nunca altera código."
        action={
          <Button size="sm" onClick={handleStart} isLoading={startScan.isPending}>
            Rodar scanner
          </Button>
        }
      />
      {isLoading ? (
        <Spinner />
      ) : !scans || scans.length === 0 ? (
        <EmptyState icon={KeyRound} title="Nenhum scan rodado ainda" />
      ) : (
        <DataTable
          columns={columns}
          rows={[...scans].reverse()}
          rowKey={(r) => r.id}
          onRowClick={(r) => navigate(`/p/${activeSlug}/secret-scans/${r.id}`)}
        />
      )}
    </Card>
  )
}
