import type { LucideIcon } from "lucide-react"
import { Card } from "./Card"
import { cn } from "../../lib/utils"

export function StatCard({
  label,
  value,
  hint,
  icon: Icon,
  tone = "neutral",
}: {
  label: string
  value: string
  hint?: string
  icon?: LucideIcon
  tone?: "neutral" | "accent"
}) {
  return (
    <Card className="p-4">
      <div className="flex items-start justify-between">
        <p className="text-xs font-medium text-[var(--color-text-muted)]">{label}</p>
        {Icon && (
          <Icon
            className={cn("size-4", tone === "accent" ? "text-[var(--color-accent)]" : "text-[var(--color-text-faint)]")}
          />
        )}
      </div>
      <p className="mt-2 text-2xl font-semibold tabular-nums text-[var(--color-text)]">{value}</p>
      {hint && <p className="mt-1 text-xs text-[var(--color-text-faint)]">{hint}</p>}
    </Card>
  )
}
