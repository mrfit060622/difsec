import { Brain } from "lucide-react"
import { cn } from "../../lib/utils"

export function Spinner({ className }: { className?: string }) {
  return (
    <div className={cn("flex flex-col items-center justify-center gap-2.5 py-14", className)} role="status" aria-label="Carregando">
      <div className="relative">
        <Brain className="size-8 text-[var(--color-accent)] [animation:brain-pulse_1.4s_ease-in-out_infinite]" />
        <span className="absolute -right-1 top-0 size-1.5 rounded-full bg-[var(--color-accent)] [animation:synapse-blink_1.4s_ease-in-out_infinite]" />
        <span className="absolute -left-1.5 top-2 size-1.5 rounded-full bg-[var(--color-accent)] [animation:synapse-blink_1.4s_ease-in-out_0.35s_infinite]" />
        <span className="absolute -bottom-1 right-1 size-1 rounded-full bg-[var(--color-accent)] [animation:synapse-blink_1.4s_ease-in-out_0.7s_infinite]" />
      </div>
      <span className="text-[11px] text-[var(--color-text-faint)]">Pensando…</span>
    </div>
  )
}
