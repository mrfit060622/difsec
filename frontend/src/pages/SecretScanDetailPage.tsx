import { useParams } from "react-router-dom"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useSecretScanDetail } from "../lib/api/queries"
import { Card, CardBody, CardHeader } from "../components/ui/Card"
import { SecretPatternBadge, StatusBadge } from "../components/ui/Badge"
import { Spinner } from "../components/ui/Spinner"
import { EmptyState } from "../components/ui/EmptyState"
import { StatCard } from "../components/ui/StatCard"
import { FileSearch, KeyRound, Tags } from "lucide-react"
import type { SecretScanFinding } from "../lib/api/types"

function groupByFile(findings: SecretScanFinding[]): { filePath: string; matches: SecretScanFinding[] }[] {
  const order: string[] = []
  const byFile = new Map<string, SecretScanFinding[]>()
  for (const finding of findings) {
    if (!byFile.has(finding.file_path)) {
      byFile.set(finding.file_path, [])
      order.push(finding.file_path)
    }
    byFile.get(finding.file_path)!.push(finding)
  }
  return order.map((filePath) => ({ filePath, matches: byFile.get(filePath)! }))
}

export function SecretScanDetailPage() {
  const { activeSlug } = useProjectContext()
  const { runId } = useParams<{ runId: string }>()
  const { data, isLoading } = useSecretScanDetail(activeSlug, Number(runId))

  if (isLoading) return <Spinner />
  if (!data) return <EmptyState title="Scan não encontrado" />

  const { run, findings } = data
  const distinctPatterns = new Set(findings.map((f) => f.pattern_name)).size
  const groupedFiles = groupByFile(findings)

  return (
    <div className="space-y-5">
      <Card>
        <CardHeader title={`Scan de segredos #${run.id}`} action={<StatusBadge status={run.status} />} />
        {run.error && (
          <CardBody>
            <p className="text-xs text-[var(--color-danger)]">{run.error}</p>
          </CardBody>
        )}
      </Card>

      <div className="grid gap-4 sm:grid-cols-3">
        <StatCard label="Arquivos verificados" value={String(run.files_scanned)} icon={FileSearch} />
        <StatCard
          label="Segredos encontrados"
          value={String(run.findings_count)}
          icon={KeyRound}
          tone={run.findings_count > 0 ? "accent" : "neutral"}
        />
        <StatCard
          label="Tipos de segredo distintos"
          value={String(distinctPatterns)}
          icon={Tags}
          tone={distinctPatterns > 0 ? "accent" : "neutral"}
        />
      </div>

      <Card>
        <CardHeader
          title="Achados"
          subtitle={
            groupedFiles.length === 0
              ? "Nenhum segredo detectado no conteúdo do repositório."
              : `${findings.length} ocorrência(s) em ${groupedFiles.length} arquivo(s). Nunca o valor real do segredo, apenas onde ele foi encontrado.`
          }
        />
        {groupedFiles.length === 0 ? (
          <CardBody>
            <p className="text-xs text-[var(--color-text-muted)]">Nenhum achado nesta rodada.</p>
          </CardBody>
        ) : (
          <CardBody className="space-y-3">
            {groupedFiles.map(({ filePath, matches }) => (
              <div key={filePath} className="rounded-lg border border-[var(--color-border)] p-3">
                <p className="mb-2 font-mono text-xs font-medium text-[var(--color-text)]">{filePath}</p>
                <div className="space-y-1.5">
                  {matches.map((finding) => (
                    <div key={finding.id} className="flex items-center justify-between gap-3 text-xs">
                      <span className="font-mono text-[var(--color-text-faint)]">linha {finding.line_number}</span>
                      <SecretPatternBadge patternName={finding.pattern_name} />
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </CardBody>
        )}
      </Card>
    </div>
  )
}
