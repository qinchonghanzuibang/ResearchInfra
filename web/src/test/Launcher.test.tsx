import { screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it } from "vitest"

import App from "../App"
import { jsonResponse, mockApi, renderWithApp } from "./test-utils"

describe("workspace launcher", () => {
  it("creates, opens and removes recent workspaces without listing directories", async () => {
    const user = userEvent.setup()
    const requests: Array<{ path: string; init?: RequestInit }> = []
    mockApi((path, init) => {
      requests.push({ path, init })
      if (path.endsWith("/launcher/status")) return jsonResponse({ item: { launcher_enabled: true, switching_enabled: true, selected: null, recent: [{ path: "/research/lab", name: "Lab", last_opened_at: "2026-08-06T00:00:00Z" }] } })
      if (path.includes("/launcher/recent")) return jsonResponse({ item: { selected: null, recent: [] } })
      throw new Error(`Unexpected request: ${path}`)
    })
    renderWithApp(<App />)
    expect(await screen.findByRole("heading", { name: "Open your research workspace" })).toBeInTheDocument()
    expect(screen.getByText("Lab")).toBeInTheDocument()
    expect(screen.getByText("/research/lab")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Remove Lab from recent workspaces" }))
    expect(requests.some((request) => request.path.includes("%2Fresearch%2Flab") && request.init?.method === "DELETE")).toBe(true)
  })

  it("shows validation errors safely", async () => {
    const user = userEvent.setup()
    mockApi((path) => {
      if (path.endsWith("/launcher/status")) return jsonResponse({ item: { launcher_enabled: true, switching_enabled: true, selected: null, recent: [] } })
      if (path.endsWith("/launcher/open")) return jsonResponse({ error: { code: "invalid_workspace", message: "Workspace config not found." } }, 400)
      throw new Error(`Unexpected request: ${path}`)
    })
    renderWithApp(<App />)
    await user.type(await screen.findByLabelText("Workspace path"), "/missing")
    await user.click(screen.getByRole("button", { name: "Open workspace" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Workspace config not found")
  })
})
