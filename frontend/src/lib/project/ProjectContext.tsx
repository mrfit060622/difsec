import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react"
import { useQuery } from "@tanstack/react-query"
import { api } from "../api/client"
import type { Project } from "../api/types"

const STORAGE_KEY = "psycortex.activeProjectSlug"

interface ProjectContextValue {
  projects: Project[]
  isLoading: boolean
  activeSlug: string
  setActiveSlug: (slug: string) => void
}

const ProjectContext = createContext<ProjectContextValue | null>(null)

export function ProjectProvider({ children }: { children: ReactNode }) {
  const { data: projects = [], isLoading } = useQuery({
    queryKey: ["projects"],
    queryFn: () => api.get<Project[]>("/projects"),
  })

  const [activeSlug, setActiveSlugState] = useState<string>(() => {
    try {
      return localStorage.getItem(STORAGE_KEY) ?? "default"
    } catch {
      return "default"
    }
  })

  useEffect(() => {
    // If the remembered slug no longer exists (project renamed/removed elsewhere), fall back to
    // whatever the backend actually has instead of silently pointing at nothing.
    if (projects.length === 0) return
    if (!projects.some((p) => p.slug === activeSlug)) {
      setActiveSlugState(projects[0].slug)
    }
  }, [projects, activeSlug])

  const setActiveSlug = (slug: string) => {
    setActiveSlugState(slug)
    try {
      localStorage.setItem(STORAGE_KEY, slug)
    } catch {
      // Per-tab state via useState still works even if persistence fails.
    }
  }

  const value = useMemo(() => ({ projects, isLoading, activeSlug, setActiveSlug }), [projects, isLoading, activeSlug])

  return <ProjectContext.Provider value={value}>{children}</ProjectContext.Provider>
}

export function useProjectContext(): ProjectContextValue {
  const ctx = useContext(ProjectContext)
  if (!ctx) throw new Error("useProjectContext must be used within ProjectProvider")
  return ctx
}
