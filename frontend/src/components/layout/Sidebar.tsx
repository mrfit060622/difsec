import { NavLink } from "react-router-dom"
import {
  BookCheck,
  Brain,
  ClipboardCheck,
  DollarSign,
  FileSearch,
  GitBranch,
  GitCompare,
  GraduationCap,
  KeyRound,
  Rocket,
  ScrollText,
  Settings,
  ShieldCheck,
  Sparkles,
  TriangleAlert,
  Users,
} from "lucide-react"
import { cn } from "../../lib/utils"
import { useProjectContext } from "../../lib/project/ProjectContext"

const navItems = [
  { to: "code-review/new", label: "Supervisão", icon: GitCompare },
  { to: "demands", label: "Demandas", icon: FileSearch },
  { to: "audits", label: "Auditorias", icon: ShieldCheck },
  { to: "secret-scans", label: "Scanner de segredos", icon: KeyRound },
  { to: "specialists", label: "Especialistas", icon: Users },
  { to: "decisions", label: "Trilha de decisão", icon: ScrollText },
  { to: "knowledge-graph", label: "Grafo de conhecimento", icon: GitBranch },
  { to: "learning", label: "Aprendizado", icon: GraduationCap },
  { to: "mentor-reviews", label: "Modo Mentor", icon: ClipboardCheck },
  { to: "skills", label: "Skills", icon: GraduationCap },
  { to: "code-access-log", label: "Log de acesso ao código", icon: ScrollText },
  { to: "deployments", label: "Implantações", icon: Rocket },
  { to: "evolution", label: "Inteligência evolutiva", icon: Sparkles },
  { to: "metrics", label: "Custo & métricas", icon: DollarSign },
  { to: "rules", label: "Regras do catálogo", icon: BookCheck },
  { to: "system-warnings", label: "Avisos do sistema", icon: TriangleAlert },
  { to: "settings", label: "Configurações", icon: Settings },
]

export function Sidebar() {
  const { activeSlug } = useProjectContext()

  return (
    <aside className="hidden w-60 shrink-0 flex-col border-r border-[var(--color-border)] bg-[var(--color-surface)] md:flex">
      <div className="flex items-center gap-2 px-5 py-5">
        <Brain className="size-6 text-[var(--color-accent)]" />
        <span className="text-sm font-semibold tracking-tight">DifSec</span>
      </div>
      <nav className="flex-1 space-y-0.5 px-3">
        {navItems.map(({ to, label, icon: Icon }) => (
          <NavLink
            key={to}
            to={`/p/${activeSlug}/${to}`}
            className={({ isActive }) =>
              cn(
                "flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm transition-colors",
                isActive
                  ? "bg-[var(--color-accent)]/12 font-medium text-[var(--color-accent)]"
                  : "text-[var(--color-text-muted)] hover:bg-[var(--color-border)]/40 hover:text-[var(--color-text)]",
              )
            }
          >
            <Icon className="size-4" />
            {label}
          </NavLink>
        ))}
      </nav>
      <div className="border-t border-[var(--color-border)] px-5 py-3 text-[10px] text-[var(--color-text-faint)]">
        <p className="text-[11px] font-semibold uppercase tracking-wide text-[var(--color-text-muted)]">DifSec</p>
        <p>Plataforma de Engenharia Cognitiva</p>
        <p className="mt-1.5">Paulo Matos · 2026</p>
      </div>
    </aside>
  )
}
