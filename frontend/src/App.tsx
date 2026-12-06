import { RouterProvider } from "react-router-dom"
import { useAuth } from "./lib/auth/AuthContext"
import { ProjectProvider } from "./lib/project/ProjectContext"
import { AnalystProfileProvider } from "./lib/analyst/AnalystProfileContext"
import { LoginPage } from "./pages/LoginPage"
import { Spinner } from "./components/ui/Spinner"
import { router } from "./routes/routes"

export function App() {
  const { status } = useAuth()

  if (status === "checking") return <Spinner className="h-screen" />
  if (status === "unauthenticated") return <LoginPage />

  return (
    <ProjectProvider>
      <AnalystProfileProvider>
        <RouterProvider router={router} />
      </AnalystProfileProvider>
    </ProjectProvider>
  )
}
