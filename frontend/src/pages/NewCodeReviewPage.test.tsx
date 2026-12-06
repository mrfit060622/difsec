import { describe, expect, it } from "vitest"
import { resolveBaseRefFromBranchName } from "./NewCodeReviewPage"

// Plano de Saneamento M11 (2026-10-10): this used to be verified by a one-off Node script
// (tests/*.mjs scratch file, never checked in) against real branch names pulled from C:\GIT —
// those exact cases are now a permanent, automated regression test instead of something that
// only ran once by hand.
describe("resolveBaseRefFromBranchName", () => {
  it("resolves a develop suffix to the literal develop branch", () => {
    expect(resolveBaseRefFromBranchName("Feature/dev1/APP_V009.6.0/R38368-on-develop")).toBe("develop")
  })

  it("resolves a hotfix suffix by finding the version segment elsewhere in the branch name", () => {
    expect(resolveBaseRefFromBranchName("Feature/dev9/APP_V009.5.1.8.19/R37978-on-hotfix")).toBe("Hotfix/APP_V009.5.1.8.19")
  })

  it("resolves a hotfix suffix embedded mid-path, with a segment after it", () => {
    expect(resolveBaseRefFromBranchName("Hotfix/dev8/LogCadastralOrdenacaoData-on-APP_V009.5.2.12/38055")).toBe(
      "Hotfix/APP_V009.5.2.12",
    )
  })

  it("is case-insensitive on the -on- suffix itself", () => {
    expect(resolveBaseRefFromBranchName("Feature/dev1/APP_V009.5.4/R38498-on-Hotfix")).toBe("Hotfix/APP_V009.5.4")
  })

  it("tolerates a doubled hyphen before the suffix", () => {
    expect(resolveBaseRefFromBranchName("Feature/dev9/APP_V009.5.1.8.20/R38810--on-hotfix")).toBe("Hotfix/APP_V009.5.1.8.20")
  })

  it("resolves a version given directly as the suffix (no literal hotfix/develop word)", () => {
    expect(resolveBaseRefFromBranchName("Feature/x/R1-on-APP_V009.3.1.ClienteX")).toBe("Hotfix/APP_V009.3.1.ClienteX")
  })

  it("returns null when the branch has no -on- suffix at all", () => {
    expect(resolveBaseRefFromBranchName("feature-x")).toBeNull()
  })

  it("returns null for a hotfix suffix with no version segment anywhere in the name", () => {
    expect(resolveBaseRefFromBranchName("Feature/develop/R36897-on-hotfix")).toBeNull()
  })

  it("returns null when the -on- suffix lands in its own path segment (a human typo, not a real case)", () => {
    expect(resolveBaseRefFromBranchName("Feature/dev9/APP_V009.5.2.12/R37165/on-hotfix")).toBeNull()
  })

  it("never guesses a bare branch with no ticket/suffix at all", () => {
    expect(resolveBaseRefFromBranchName("Hotfix/APP_V009.5.2.12")).toBeNull()
  })
})
