import { Sparkles } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useAnalyzeEvolutionNow, useEvolutionSuggestions, useReviewEvolutionSuggestion } from "../lib/api/queries"
import { Card, CardHeader } from "../components/ui/Card"
import { Badge } from "../components/ui/Badge"
import { Button } from "../components/ui/Button"
import { EmptyState } from "../components/ui/EmptyState"
import { Spinner } from "../components/ui/Spinner"
import { t } from "../lib/i18n/labels"

const statusTone = { proposed: "info", accepted: "success", dismissed: "neutral" } as const

export function EvolutionPage() {
  const { activeSlug } = useProjectContext()
  const { data: suggestions, isLoading } = useEvolutionSuggestions(activeSlug)
  const analyzeNow = useAnalyzeEvolutionNow(activeSlug)
  const review = useReviewEvolutionSuggestion(activeSlug)

  return (
    <Card>
      <CardHeader
        title="Inteligência evolutiva"
        subtitle="Padrões detectados no histórico do Comitê. Sempre revisável por humano, nunca aplicado automaticamente."
        action={
          <Button size="sm" variant="secondary" onClick={() => analyzeNow.mutate()} isLoading={analyzeNow.isPending}>
            Analisar agora
          </Button>
        }
      />
      {isLoading ? (
        <Spinner />
      ) : !suggestions || suggestions.length === 0 ? (
        <EmptyState icon={Sparkles} title="Nenhum padrão detectado ainda" description="Precisa de várias rodadas do Comitê acumuladas para o mesmo especialista/tipo de mudança." />
      ) : (
        <div className="divide-y divide-[var(--color-border)]">
          {suggestions.map((s) => (
            <div key={s.id} className="px-5 py-4">
              <div className="mb-1.5 flex items-center justify-between">
                <span className="text-sm font-medium">
                  {s.specialist_key} · {s.change_type}
                </span>
                <Badge tone={statusTone[s.status]}>{t.evolutionStatus(s.status)}</Badge>
              </div>
              <p className="text-sm text-[var(--color-text-muted)]">{s.pattern_description}</p>
              <p className="mt-1 text-xs text-[var(--color-text-faint)]">
                {s.supporting_round_count} rodada(s) de evidência · sugestão: {s.suggested_action}
              </p>
              {s.status === "proposed" && (
                <div className="mt-2 flex gap-2">
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => review.mutate({ suggestionId: s.id, status: "accepted" })}
                    isLoading={review.isPending}
                  >
                    Aceitar
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => review.mutate({ suggestionId: s.id, status: "dismissed" })}
                    isLoading={review.isPending}
                  >
                    Descartar
                  </Button>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </Card>
  )
}
