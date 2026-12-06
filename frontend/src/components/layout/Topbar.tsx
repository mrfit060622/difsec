import { useState } from "react"
import { useNavigate } from "react-router-dom"
import { LogOut, Moon, Plus, Sun, UserCircle } from "lucide-react"
import { useProjectContext } from "../../lib/project/ProjectContext"
import { useAnalystProfile, type AnalystLevel } from "../../lib/analyst/AnalystProfileContext"
import { useAuth, hasStoredCredentials } from "../../lib/auth/AuthContext"
import { useTheme } from "../../lib/theme/useTheme"
import { Button } from "../ui/Button"
import { Dialog } from "../ui/Dialog"
import { Input, Label } from "../ui/Field"

const LEVEL_LABELS: Record<AnalystLevel, string> = {
  iniciante: "Iniciante",
  intermediario: "Intermediário",
  avancado: "Avançado",
}

function AnalystProfileButton() {
  const { profile, setProfile } = useAnalystProfile()
  const [open, setOpen] = useState(false)
  const [name, setName] = useState(profile.name)
  const [level, setLevel] = useState<AnalystLevel>(profile.level)

  const openDialog = () => {
    setName(profile.name)
    setLevel(profile.level)
    setOpen(true)
  }

  const save = () => {
    setProfile({ name: name.trim(), level })
    setOpen(false)
  }

  return (
    <>
      <Button size="sm" variant="ghost" onClick={openDialog} aria-label="Quem está operando">
        <UserCircle className="size-4" />
        {profile.name || "Quem está operando?"}
      </Button>
      <Dialog open={open} onClose={() => setOpen(false)} title="Quem está operando">
        <div className="space-y-4">
          <p className="text-xs text-[var(--color-text-faint)]">
            Autodeclarado, só neste navegador. Não é login, não protege nada. Usado para personalizar o Modo
            Mentor e acompanhar sua evolução na tela de Skills.
          </p>
          <div>
            <Label>Nome</Label>
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Seu nome" autoFocus />
          </div>
          <div>
            <Label>Nível</Label>
            <select
              value={level}
              onChange={(e) => setLevel(e.target.value as AnalystLevel)}
              className="w-full rounded-lg border border-[var(--color-border)] bg-[var(--color-bg)] px-3 py-2 text-sm text-[var(--color-text)] focus:border-[var(--color-accent)] focus:outline-none"
            >
              {Object.entries(LEVEL_LABELS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </div>
          <div className="flex justify-end">
            <Button onClick={save}>Salvar</Button>
          </div>
        </div>
      </Dialog>
    </>
  )
}

export function Topbar() {
  const { projects, activeSlug, setActiveSlug } = useProjectContext()
  const { logout } = useAuth()
  const { theme, setTheme } = useTheme()
  const navigate = useNavigate()

  const handleProjectChange = (slug: string) => {
    setActiveSlug(slug)
    navigate(`/p/${slug}/demands`)
  }

  return (
    <header className="flex h-14 shrink-0 items-center justify-between border-b border-[var(--color-border)] bg-[var(--color-surface)] px-5">
      <select
        value={activeSlug}
        onChange={(e) => handleProjectChange(e.target.value)}
        className="rounded-lg border border-[var(--color-border)] bg-[var(--color-bg)] px-2.5 py-1.5 text-sm font-medium text-[var(--color-text)] focus:outline-none"
      >
        {projects.map((project) => (
          <option key={project.slug} value={project.slug}>
            {project.name}
          </option>
        ))}
      </select>

      <div className="flex items-center gap-1.5">
        <Button size="sm" variant="secondary" onClick={() => navigate(`/p/${activeSlug}/demands/new`)}>
          <Plus className="size-3.5" />
          Nova demanda
        </Button>
        <AnalystProfileButton />
        <Button
          size="sm"
          variant="ghost"
          aria-label="Alternar tema"
          onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
        >
          {theme === "dark" ? <Sun className="size-4" /> : <Moon className="size-4" />}
        </Button>
        {hasStoredCredentials() && (
          <Button size="sm" variant="ghost" onClick={logout} aria-label="Sair">
            <LogOut className="size-4" />
          </Button>
        )}
      </div>
    </header>
  )
}
