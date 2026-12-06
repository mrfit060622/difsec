import { render, screen } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"
import { SystemWarningsPage } from "./SystemWarningsPage"
import { ProjectProvider } from "../lib/project/ProjectContext"

// Mocks the thin fetch wrapper directly rather than the network (MSW is overkill for this one
// page) — Plano de Saneamento M11 (2026-10-10), first frontend component test in this codebase.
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
          <SystemWarningsPage />
        </ProjectProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => {
  mockedGet.mockReset()
})

describe("SystemWarningsPage", () => {
  it("shows the empty state when there are no warnings", async () => {
    mockedGet.mockImplementation((path: string) => {
      if (path === "/projects") return Promise.resolve([{ slug: "default", id: 1, name: "Default" }])
      if (path === "/system-warnings") return Promise.resolve([])
      throw new Error(`unexpected path in test: ${path}`)
    })

    renderPage()

    expect(await screen.findByText("Nenhum aviso registrado")).toBeInTheDocument()
  })

  it("renders a recorded warning's source and message", async () => {
    mockedGet.mockImplementation((path: string) => {
      if (path === "/projects") return Promise.resolve([{ slug: "default", id: 1, name: "Default" }])
      if (path === "/system-warnings") {
        return Promise.resolve([
          {
            id: 1,
            source: "demand_service._maybe_materialize_demand_artifacts",
            message: "falha simulada",
            project_id: null,
            demand_id: 42,
            created_at: "2026-10-10T12:00:00Z",
          },
        ])
      }
      throw new Error(`unexpected path in test: ${path}`)
    })

    renderPage()

    expect(await screen.findByText("demand_service._maybe_materialize_demand_artifacts")).toBeInTheDocument()
    expect(screen.getByText("falha simulada")).toBeInTheDocument()
    expect(screen.getByText("#42")).toBeInTheDocument()
  })
})
