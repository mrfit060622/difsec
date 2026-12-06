import { useEffect } from "react"
import { Navigate, useParams } from "react-router-dom"
import { useProjectContext } from "../../lib/project/ProjectContext"
import { AppShell } from "./AppShell"
import { Spinner } from "../ui/Spinner"

/** Keeps ProjectContext's activeSlug in sync with the :slug URL segment: the URL is the source
 * of truth while navigating; context only remembers the last slug for the "/" redirect and for
 * components that can't read the URL directly (e.g. a mutation's onSuccess callback). */
export function ProjectLayout() {
  const { slug } = useParams<{ slug: string }>()
  const { projects, isLoading, activeSlug, setActiveSlug } = useProjectContext()

  useEffect(() => {
    if (slug && slug !== activeSlug) setActiveSlug(slug)
  }, [slug, activeSlug, setActiveSlug])

  if (isLoading) return <Spinner className="h-screen" />
  if (projects.length > 0 && slug && !projects.some((p) => p.slug === slug)) {
    return <Navigate to={`/p/${projects[0].slug}/demands`} replace />
  }

  return <AppShell />
}
