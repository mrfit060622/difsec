import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { RulesPage } from "./RulesPage"
import type { CatalogRule } from "../lib/api/types"

// PLANO-DIFSEC E2 — the "Regras" screen. Mocks the fetch wrapper, like SystemWarningsPage.test.
vi.mock("../lib/api/client", () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
}))

import { api } from "../lib/api/client"

const mockedGet = api.get as unknown as ReturnType<typeof vi.fn>
const mockedPut = api.put as unknown as ReturnType<typeof vi.fn>

const OBR01: CatalogRule = {
  id: "OBR-01",
  nome: "Procedure com transação exige TRY/CATCH e ROLLBACK",
  categoria: "integridade",
  tipo: "obrigatoria",
  alvo: ["sql_proc"],
  status: "ativa",
  versao: 1,
  parametros: { recomendacoes_aviso: ["THROW no CATCH"] },
  severidade: { elemento_novo: "bloqueante", elemento_alterado: "bloqueante" },
  descricao: "Transação sem TRY/CATCH.",
  remediacao: "Envolver em TRY/CATCH.",
  referencia: null,
  exemplos: [
    { tipo: "certo", descricao: "Padrão aceito", conteudo: "CREATE PROCEDURE p AS BEGIN TRY BEGIN TRAN; COMMIT; END TRY" },
    { tipo: "errado", descricao: "Sem TRY", conteudo: "CREATE PROCEDURE p AS BEGIN TRAN; COMMIT;" },
  ],
  atualizado_em: "2026-10-22T12:00:00",
  atualizado_por: "seed-E2",
  tem_verificador: false,
}

function renderPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <RulesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  try {
    localStorage.clear()
  } catch {
    // jsdom storage unavailable: nothing to clear.
  }
  mockedGet.mockImplementation((path: string) => {
    if (path === "/catalog/meta") {
      return Promise.resolve({
        tipos: ["obrigatoria", "convencao"],
        status: ["rascunho", "aviso", "ativa", "inativa"],
        severidades: ["bloqueante", "exige_correcao", "aviso", "divida", "ignorar"],
        situacoes: ["elemento_novo", "elemento_alterado", "elemento_nao_tocado", "chamada_nova"],
        administradores: ["dev5", "dev9"],
      })
    }
    if (path === "/catalog/rules") return Promise.resolve([OBR01])
    if (path === "/catalog/rules/OBR-01/history") return Promise.resolve([])
    throw new Error(`unexpected path in test: ${path}`)
  })
})

afterEach(() => {
  mockedGet.mockReset()
  mockedPut.mockReset()
})

describe("RulesPage", () => {
  it("lists the catalog and is read-only for someone outside the admin profile", async () => {
    renderPage()

    expect(await screen.findByText("Procedure com transação exige TRY/CATCH e ROLLBACK")).toBeInTheDocument()
    expect(screen.getByText(/Só consulta\. Podem editar: dev5, dev9/)).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /Salvar nova versão/ })).toBeDisabled()
  })

  it("lets an admin save a new version with the severity changed and a reason", async () => {
    const user = userEvent.setup()
    mockedPut.mockResolvedValue({
      regra: { ...OBR01, versao: 2, severidade: { ...OBR01.severidade, elemento_alterado: "aviso" } },
      alterada: true,
      publicada: true,
      status_pedido: "ativa",
      validacao: { verificado: false, aprovada: true, mensagem: "OBR-01 ainda não tem verificador registrado", exemplos: [] },
    })
    renderPage()
    await screen.findByText("Procedure com transação exige TRY/CATCH e ROLLBACK")

    await user.type(screen.getByPlaceholderText("Ex.: dev9"), "PMatos")
    expect(await screen.findByText(/Você está no perfil Administrador do catálogo/)).toBeInTheDocument()

    const severitySelects = screen.getAllByDisplayValue("bloqueante")
    await user.selectOptions(severitySelects[1], "aviso")
    // The reason is the last text field of the editor.
    await user.type(screen.getAllByRole("textbox").at(-1)!, "rebaixar alterado")
    await user.click(screen.getByRole("button", { name: /Salvar nova versão/ }))

    await waitFor(() => expect(mockedPut).toHaveBeenCalledTimes(1))
    const [path, body] = mockedPut.mock.calls[0]
    expect(path).toBe("/catalog/rules/OBR-01")
    expect(body.alterado_por).toBe("PMatos")
    expect(body.motivo).toBe("rebaixar alterado")
    expect(body.regra.severidade).toEqual({ elemento_novo: "bloqueante", elemento_alterado: "aviso" })
    expect(body.regra.parametros).toEqual({ recomendacoes_aviso: ["THROW no CATCH"] })
    expect(await screen.findByText(/Versão 2 gravada como/)).toBeInTheDocument()
  })
})
