import { Link } from "react-router-dom"
import { ClipboardCheck } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useMentorReviewsPending } from "../lib/api/queries"
import { Card, CardHeader } from "../components/ui/Card"
import { EmptyState } from "../components/ui/EmptyState"
import { Spinner } from "../components/ui/Spinner"
import { formatDateTime } from "../lib/utils"

export function MentorReviewsPendingPage() {
  const { activeSlug } = useProjectContext()
  const { data: reviews, isLoading } = useMentorReviewsPending(activeSlug)

  return (
    <Card>
      <CardHeader
        title="Modo Mentor: pontos de observação"
        subtitle="Demandas cuja revisão pós-entrega teve ao menos uma resposta errada no quiz. Nunca bloqueia nada."
      />
      {isLoading ? (
        <Spinner />
      ) : !reviews || reviews.length === 0 ? (
        <EmptyState icon={ClipboardCheck} title="Nenhum ponto de observação" description="Ou o Modo Mentor está desligado, ou todo mundo acertou o quiz até agora." />
      ) : (
        <div className="divide-y divide-[var(--color-border)]">
          {reviews.map((review) => (
            <Link
              key={review.id}
              to={`/p/${activeSlug}/demands/${review.demand_id}/mentor-review`}
              className="flex items-center justify-between px-5 py-3 text-sm hover:bg-[var(--color-border)]/20"
            >
              <span>Demanda #{review.demand_id}</span>
              <span className="text-xs text-[var(--color-text-faint)]">{formatDateTime(review.answered_at)}</span>
            </Link>
          ))}
        </div>
      )}
    </Card>
  )
}
