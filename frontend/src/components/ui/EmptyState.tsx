import type { LucideIcon } from "lucide-react"

export function EmptyState({ icon: Icon, title, description }: { icon?: LucideIcon; title: string; description?: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 py-14 text-center">
      {Icon && <Icon className="size-8 text-[var(--color-text-faint)]" />}
      <p className="text-sm font-medium text-[var(--color-text)]">{title}</p>
      {description && <p className="max-w-sm text-xs text-[var(--color-text-muted)]">{description}</p>}
    </div>
  )
}
