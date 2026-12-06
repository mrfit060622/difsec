import { useState } from "react"
import { useParams } from "react-router-dom"
import { GraduationCap } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useAnalystProfile } from "../lib/analyst/AnalystProfileContext"
import { useMentorReview, useSubmitMentorQuiz } from "../lib/api/queries"
import { Card, CardBody, CardHeader } from "../components/ui/Card"
import { Spinner } from "../components/ui/Spinner"
import { EmptyState } from "../components/ui/EmptyState"
import { Button } from "../components/ui/Button"
import { Badge } from "../components/ui/Badge"
import { cn } from "../lib/utils"

export function MentorReviewPage() {
  const { activeSlug } = useProjectContext()
  const { demandId } = useParams<{ demandId: string }>()
  const { data: review, isLoading, isError } = useMentorReview(activeSlug, Number(demandId))
  const submitQuiz = useSubmitMentorQuiz(activeSlug, Number(demandId))
  const { profile } = useAnalystProfile()
  const [answers, setAnswers] = useState<Record<number, number>>({})

  if (isLoading) return <Spinner />
  if (isError || !review)
    return (
      <EmptyState
        icon={GraduationCap}
        title="Nenhuma revisão do Modo Mentor disponível"
        description="Modo Mentor está desligado para este projeto, a geração ainda não rodou, ou foi pulada (timeout/baixa confiança)."
      />
    )

  const alreadyAnswered = review.answers !== null

  const handleSubmit = () => {
    const ordered = review.quiz.map((_, i) => answers[i] ?? -1)
    submitQuiz.mutate({
      answers: ordered,
      answered_by: profile.name || undefined,
      answered_by_level: profile.name ? profile.level : undefined,
    })
  }

  return (
    <div className="space-y-5">
      <Card>
        <CardHeader title="Explicação" action={review.needs_observation && <Badge tone="warning">Precisa de reforço</Badge>} />
        <CardBody>
          <div className="prose prose-sm max-w-none whitespace-pre-wrap text-sm text-[var(--color-text)]">
            {review.explanation_markdown}
          </div>
        </CardBody>
      </Card>

      <Card>
        <CardHeader title="Quiz de compreensão" />
        <CardBody className="space-y-5">
          {review.quiz.map((question, qIndex) => {
            const selected = alreadyAnswered ? review.answers![qIndex] : answers[qIndex]
            return (
              <div key={qIndex}>
                <p className="mb-2 text-sm font-medium">{question.question}</p>
                <div className="space-y-1.5">
                  {question.options.map((option, oIndex) => {
                    const isCorrect = alreadyAnswered && oIndex === question.correct_index
                    const isWrongPick = alreadyAnswered && selected === oIndex && oIndex !== question.correct_index
                    return (
                      <button
                        key={oIndex}
                        disabled={alreadyAnswered}
                        onClick={() => setAnswers((prev) => ({ ...prev, [qIndex]: oIndex }))}
                        className={cn(
                          "block w-full rounded-lg border px-3 py-2 text-left text-sm transition-colors",
                          selected === oIndex ? "border-[var(--color-accent)]" : "border-[var(--color-border)]",
                          isCorrect && "bg-[var(--color-success)]/10 border-[var(--color-success)]",
                          isWrongPick && "bg-[var(--color-danger)]/10 border-[var(--color-danger)]",
                          !alreadyAnswered && "hover:bg-[var(--color-border)]/30",
                        )}
                      >
                        {option}
                      </button>
                    )
                  })}
                </div>
              </div>
            )
          })}
          {!alreadyAnswered && (
            <Button onClick={handleSubmit} isLoading={submitQuiz.isPending} disabled={Object.keys(answers).length < review.quiz.length}>
              Enviar respostas
            </Button>
          )}
        </CardBody>
      </Card>
    </div>
  )
}
