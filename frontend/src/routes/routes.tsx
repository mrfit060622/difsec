import { lazy, Suspense } from "react"
import { createBrowserRouter } from "react-router-dom"
import { ProjectLayout } from "../components/layout/ProjectLayout"
import { RootRedirect } from "../components/layout/RootRedirect"
import { Spinner } from "../components/ui/Spinner"
import { DemandsListPage } from "../pages/DemandsListPage"
import { NewDemandPage } from "../pages/NewDemandPage"
import { NewCodeReviewPage } from "../pages/NewCodeReviewPage"
import { AuditsListPage } from "../pages/AuditsListPage"
import { AuditDetailPage } from "../pages/AuditDetailPage"
import { SecretScansListPage } from "../pages/SecretScansListPage"
import { SecretScanDetailPage } from "../pages/SecretScanDetailPage"
import { SpecialistsPage } from "../pages/SpecialistsPage"
import { DecisionsPage } from "../pages/DecisionsPage"
import { LearningPage } from "../pages/LearningPage"
import { EvolutionPage } from "../pages/EvolutionPage"
import { MentorReviewPage } from "../pages/MentorReviewPage"
import { MentorReviewsPendingPage } from "../pages/MentorReviewsPendingPage"
import { SkillsPage } from "../pages/SkillsPage"
import { CodeAccessLogPage } from "../pages/CodeAccessLogPage"
import { DeploymentsPage } from "../pages/DeploymentsPage"
import { SystemWarningsPage } from "../pages/SystemWarningsPage"
import { RulesPage } from "../pages/RulesPage"
import { SettingsPage } from "../pages/SettingsPage"
import { NotFoundPage } from "../pages/NotFoundPage"

// Code-split: react-force-graph-2d (canvas/d3-force), recharts, and react-diff-view + lowlight/
// highlight.js (syntax-highlighted diff rendering) are the heaviest dependencies in the app;
// none of them are needed until the user actually opens these pages.
const KnowledgeGraphPage = lazy(() => import("../pages/KnowledgeGraphPage").then((m) => ({ default: m.KnowledgeGraphPage })))
const MetricsPage = lazy(() => import("../pages/MetricsPage").then((m) => ({ default: m.MetricsPage })))
const DemandDetailPage = lazy(() => import("../pages/DemandDetailPage").then((m) => ({ default: m.DemandDetailPage })))

function withSuspense(element: React.ReactNode) {
  return <Suspense fallback={<Spinner />}>{element}</Suspense>
}

export const router = createBrowserRouter([
  { path: "/", element: <RootRedirect /> },
  {
    path: "/p/:slug",
    element: <ProjectLayout />,
    children: [
      { path: "demands", element: <DemandsListPage /> },
      { path: "demands/new", element: <NewDemandPage /> },
      { path: "code-review/new", element: <NewCodeReviewPage /> },
      { path: "demands/:demandId", element: withSuspense(<DemandDetailPage />) },
      { path: "demands/:demandId/mentor-review", element: <MentorReviewPage /> },
      { path: "audits", element: <AuditsListPage /> },
      { path: "audits/:runId", element: <AuditDetailPage /> },
      { path: "secret-scans", element: <SecretScansListPage /> },
      { path: "secret-scans/:runId", element: <SecretScanDetailPage /> },
      { path: "specialists", element: <SpecialistsPage /> },
      { path: "decisions", element: <DecisionsPage /> },
      { path: "knowledge-graph", element: withSuspense(<KnowledgeGraphPage />) },
      { path: "learning", element: <LearningPage /> },
      { path: "mentor-reviews", element: <MentorReviewsPendingPage /> },
      { path: "skills", element: <SkillsPage /> },
      { path: "code-access-log", element: <CodeAccessLogPage /> },
      { path: "deployments", element: <DeploymentsPage /> },
      { path: "system-warnings", element: <SystemWarningsPage /> },
      { path: "rules", element: <RulesPage /> },
      { path: "evolution", element: <EvolutionPage /> },
      { path: "metrics", element: withSuspense(<MetricsPage />) },
      { path: "settings", element: <SettingsPage /> },
    ],
  },
  { path: "*", element: <NotFoundPage /> },
])
