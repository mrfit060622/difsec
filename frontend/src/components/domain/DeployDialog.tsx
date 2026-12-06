import { useEffect, useRef, useState } from "react"
import { AlertTriangle, Check, Sparkles } from "lucide-react"
import { Dialog } from "../ui/Dialog"
import { Button } from "../ui/Button"
import { Spinner } from "../ui/Spinner"
import { useDeploymentPlan, useDeploymentTargets, useStartDeployment } from "../../lib/api/queries"

const TYPE_LABELS: Record<string, string> = {
  database: "Banco",
  iis: "IIS",
  windows_service: "Serviço",
}

export function DeployDialog({
  open,
  onClose,
  slug,
  demandId,
  onStarted,
}: {
  open: boolean
  onClose: () => void
  slug: string
  demandId: number
  onStarted: (deploymentRunId: number) => void
}) {
  const { data: targetsData, isLoading: targetsLoading } = useDeploymentTargets(slug, open, demandId)
  const [selectedTargets, setSelectedTargets] = useState<string[]>([])
  const initializedFromSuggestions = useRef(false)

  // ADR-0036: pre-checks only what the demand's own text plausibly touched (usually 0-2 targets,
  // never everything) — a starting point, not a default of "everything enabled" (that would
  // recreate exactly the blast radius ADR-0034/0035 exist to eliminate on a project with dozens
  // of targets). No suggestion at all still starts empty; the human always reviews and can
  // freely add/remove before confirming. Applied once per dialog open, not on every background
  // refetch (e.g. window refocus), so it never clobbers a manual edit mid-session.
  useEffect(() => {
    if (!open) {
      initializedFromSuggestions.current = false
      return
    }
    if (targetsData && !initializedFromSuggestions.current) {
      setSelectedTargets(targetsData.targets.filter((t) => t.suggested).map((t) => t.name))
      initializedFromSuggestions.current = true
    }
  }, [open, targetsData])

  const { data: plan, isLoading: planLoading } = useDeploymentPlan(slug, demandId, open && selectedTargets.length > 0, selectedTargets)
  const startDeployment = useStartDeployment(slug, demandId)
  const [confirmed, setConfirmed] = useState(false)
  const [overrideBy, setOverrideBy] = useState("")
  const [overrideReason, setOverrideReason] = useState("")

  const handleClose = () => {
    setConfirmed(false)
    setSelectedTargets([])
    setOverrideBy("")
    setOverrideReason("")
    onClose()
  }

  const handleConfirm = async () => {
    const result = await startDeployment.mutateAsync(
      plan?.override_required
        ? { targets: selectedTargets, override_by: overrideBy.trim(), override_reason: overrideReason.trim() }
        : selectedTargets
    )
    setConfirmed(false)
    onStarted(result.deployment_run_id)
  }

  const toggleTarget = (target: string) => {
    setConfirmed(false)
    setSelectedTargets((prev) => (prev.includes(target) ? prev.filter((t) => t !== target) : [...prev, target]))
  }

  const isLoading = targetsLoading
  const noTargetsConfigured = !targetsLoading && (targetsData?.targets.length ?? 0) === 0

  return (
    <Dialog open={open} onClose={handleClose} title="Implantar esta demanda">
      {isLoading ? (
        <Spinner />
      ) : noTargetsConfigured ? (
        <div className="flex items-start gap-2 rounded-lg bg-[var(--color-danger)]/10 p-3 text-sm text-[var(--color-danger)]">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" />
          <span>Projeto sem perfil de implantação configurado. Defina-o em Configurações.</span>
        </div>
      ) : (
        <div className="space-y-4">
          <div className="space-y-2">
            <p className="text-sm font-medium">O que esta implantação deve alterar?</p>
            <p className="text-xs text-[var(--color-text-muted)]">
              Marque só o que esta demanda de fato mudou — desmarcar um alvo remove completamente os passos dele
              abaixo (nenhum backup, parada ou cópia é feita para um alvo não selecionado).{" "}
              {targetsData?.targets.some((t) => t.suggested) && (
                <>
                  <Sparkles className="inline size-3 text-[var(--color-accent)]" /> marca o que o texto da demanda
                  sugere — é só um ponto de partida, revise antes de confirmar.
                </>
              )}
            </p>
            <div className="flex flex-wrap gap-2">
              {[...(targetsData?.targets ?? [])]
                .sort((a, b) => a.type.localeCompare(b.type) || a.name.localeCompare(b.name))
                .map((target) => (
                  <label
                    key={target.name}
                    className="flex items-center gap-1.5 rounded-full border border-[var(--color-border)] px-3 py-1.5 text-sm"
                  >
                    <input
                      type="checkbox"
                      checked={selectedTargets.includes(target.name)}
                      onChange={() => toggleTarget(target.name)}
                    />
                    <span className="text-[10px] font-medium text-[var(--color-text-faint)]">
                      {TYPE_LABELS[target.type] ?? target.type}
                    </span>
                    <span>{target.name}</span>
                    {target.suggested && <Sparkles className="size-3 text-[var(--color-accent)]" aria-label="Sugerido" />}
                  </label>
                ))}
            </div>
          </div>

          {selectedTargets.length === 0 ? (
            <p className="text-sm text-[var(--color-text-muted)]">Selecione ao menos um alvo para ver os passos.</p>
          ) : planLoading ? (
            <Spinner />
          ) : !plan?.allowed ? (
            <div className="flex items-start gap-2 rounded-lg bg-[var(--color-danger)]/10 p-3 text-sm text-[var(--color-danger)]">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" />
              <span>{plan?.reason ?? "Implantação não permitida para esta demanda."}</span>
            </div>
          ) : (
            <>
              <p className="text-sm text-[var(--color-text-muted)]">
                Os passos abaixo vão rodar, nesta ordem, contra o ambiente real configurado neste projeto. Backup
                (banco/arquivos) sempre acontece antes de qualquer passo destrutivo. Se algo falhar, os dados até
                esse ponto podem ser revertidos.
              </p>
              <ol className="space-y-2">
                {plan.steps.map((step, i) => (
                  <li key={step.name} className="flex items-start gap-2.5 text-sm">
                    <span className="mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full bg-[var(--color-border)] text-[10px] font-medium">
                      {i + 1}
                    </span>
                    <span>{step.description}</span>
                  </li>
                ))}
              </ol>
              {plan.override_required && (
                <div className="space-y-2 rounded-lg border border-[var(--color-danger)] bg-[var(--color-danger)]/10 p-3 text-sm">
                  <div className="flex items-start gap-2 text-[var(--color-danger)]">
                    <AlertTriangle className="mt-0.5 size-4 shrink-0" />
                    <span>{plan.reason}</span>
                  </div>
                  <input
                    className="w-full rounded-lg border border-[var(--color-border)] bg-[var(--color-bg)] px-3 py-2 text-sm text-[var(--color-text)] focus:border-[var(--color-accent)] focus:outline-none"
                    placeholder="Quem confirma a implantação (nome)"
                    value={overrideBy}
                    onChange={(e) => setOverrideBy(e.target.value)}
                  />
                  <textarea
                    className="w-full rounded-lg border border-[var(--color-border)] bg-[var(--color-bg)] px-3 py-2 text-sm text-[var(--color-text)] focus:border-[var(--color-accent)] focus:outline-none min-h-20 resize-y"
                    placeholder="Motivo para implantar apesar do veredito do Comitê (fica registrado na implantação)"
                    value={overrideReason}
                    onChange={(e) => setOverrideReason(e.target.value)}
                  />
                </div>
              )}
              <label className="flex items-start gap-2 rounded-lg border border-[var(--color-border)] p-3 text-sm">
                <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} className="mt-0.5" />
                <span>Revisei os passos acima e confirmo que quero implantar esta mudança agora, no ambiente real.</span>
              </label>
            </>
          )}

          {startDeployment.isError && (
            <p className="text-xs text-[var(--color-danger)]">{(startDeployment.error as Error).message}</p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={handleClose}>
              Cancelar
            </Button>
            <Button
              variant="danger"
              disabled={
                !confirmed ||
                selectedTargets.length === 0 ||
                !plan?.allowed ||
                (!!plan?.override_required && (!overrideBy.trim() || !overrideReason.trim()))
              }
              isLoading={startDeployment.isPending}
              onClick={handleConfirm}
            >
              <Check className="size-3.5" />
              Implantar agora
            </Button>
          </div>
        </div>
      )}
    </Dialog>
  )
}
