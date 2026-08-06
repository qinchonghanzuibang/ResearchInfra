import { screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it } from "vitest"

import { OnboardingPanel } from "../pages/OnboardingPanel"
import { jsonResponse, mockApi, renderWithApp } from "./test-utils"

describe("adaptive onboarding", () => {
  it("shows real progress and can be dismissed", async () => {
    const user = userEvent.setup()
    mockApi((path, init) => {
      if (path.endsWith("/onboarding") && init?.method === "POST") return jsonResponse({ item: { completed: true, show: false, empty: false, steps: [] } })
      if (path.endsWith("/onboarding")) return jsonResponse({ item: { completed: false, show: true, empty: false, steps: [
        { id: "import", label: "Import papers or bibliography", complete: true },
        { id: "inspect", label: "Inspect extracted text", complete: false },
      ] } })
      throw new Error(`Unexpected request: ${path}`)
    })
    renderWithApp(<OnboardingPanel />)
    expect(await screen.findByRole("heading", { name: "A clean, inspectable workspace" })).toBeInTheDocument()
    expect(screen.getByText("Completed from workspace state")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: /Import papers/ })).toHaveAttribute("href", "/import")
    await user.click(screen.getByRole("button", { name: "Dismiss onboarding" }))
  })
})
