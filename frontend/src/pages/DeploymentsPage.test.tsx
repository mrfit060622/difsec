import { render, screen } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"
import { DeploymentsPage } from "./DeploymentsPage"
import { ProjectProvider } from "../lib/project/ProjectContext"

// Plano de Saneamento: "Implantações" was a real, populated feature (27 real deployment runs)
// with no dedicated list page before this — same mocked-api-client approach as
// SystemWarningsPage.test.tsx (first component test in this codebase).
vi.mock("../lib/api/client", () => ({
  api: { get: vi.fn() },
}))

import { api } from "../lib/api/client"

const mockedGet = api.get as unknown as ReturnType<typeof vi.fn>

function renderPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <ProjectProvider>
          <DeploymentsPage />
        </ProjectProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => {
  mockedGet.mockReset()
})

describe("DeploymentsPage", () => {
  it("shows the empty state when there are no deployment runs", async () => {
    mockedGet.mockImplementation((path: string) => {
      if (path === "/projects") return Promise.resolve([{ slug: "default", id: 1, name: "Default" }])
      if (path === "/projects/default/deployments") return Promise.resolve([])
      throw new Error(`unexpected path in test: ${path}`)
    })

    renderPage()

    expect(await screen.findByText("Nenhuma implantação registrada ainda")).toBeInTheDocument()
  })

  it("renders a deployment run's action, status, step summary, and demand link", async () => {
    mockedGet.mockImplementation((path: string) => {
      if (path === "/projects") return Promise.resolve([{ slug: "default", id: 1, name: "Default" }])
      if (path === "/projects/default/deployments") {
        return Promise.resolve([
          {
            id: 7,
            project_id: 1,
            demand_id: 99,
            action: "deploy",
            status: "completed",
            steps: [
              { name: "Backup", status: "completed", started_at: null, finished_at: null, detail: "", error: null },
              { name: "Publicar", status: "completed", started_at: null, finished_at: null, detail: "", error: null },
            ],
            backup_refs: {},
            reverted_by_run_id: null,
            started_at: "2026-10-10T12:00:00Z",
            finished_at: "2026-10-10T12:01:00Z",
            error: null,
            created_at: "2026-10-10T12:00:00Z",
          },
        ])
      }
      throw new Error(`unexpected path in test: ${path}`)
    })

    renderPage()

    expect(await screen.findByText("Implantação")).toBeInTheDocument()
    expect(screen.getByText("2/2 passo(s) concluído(s)")).toBeInTheDocument()
    expect(screen.getByText("#99")).toBeInTheDocument()
  })
})
