import { EmptyState } from "../components/ui/EmptyState"

export function NotFoundPage() {
  return (
    <div className="flex h-full items-center justify-center">
      <EmptyState title="Página não encontrada" />
    </div>
  )
}
