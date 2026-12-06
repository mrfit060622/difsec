import { Navigate } from "react-router-dom"
import { useProjectContext } from "../../lib/project/ProjectContext"
import { Spinner } from "../ui/Spinner"

export function RootRedirect() {
  const { activeSlug, isLoading } = useProjectContext()
  if (isLoading) return <Spinner className="h-screen" />
  return <Navigate to={`/p/${activeSlug}/demands`} replace />
}
