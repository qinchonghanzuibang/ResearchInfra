import { screen, waitFor } from "@testing-library/react"
import { describe, expect, it } from "vitest"

import App from "../App"
import { dashboard, jsonResponse, mockApi, renderWithApp } from "./test-utils"

describe("application shell and dashboard states", () => {
  it("renders persistent navigation and an actionable dashboard", async () => {
    mockApi((path) => {
      if (path.endsWith("/launcher/status")) return jsonResponse({ item: { launcher_enabled: true, switching_enabled: true, selected: { name: "Demo Lab", path: "/workspace" }, recent: [] } })
      if (path.endsWith("/workspace")) return jsonResponse({ name: "Demo Lab", schema_version: "1", package_version: "0.2.0", workspace_path: "/workspace" })
      if (path.endsWith("/diagnostics")) return jsonResponse({ item: { index: { state: "ready" }, warnings: [] } })
      if (path.endsWith("/dashboard")) return jsonResponse(dashboard)
      if (path.endsWith("/onboarding")) return jsonResponse({ item: { completed: true, show: false, empty: false, steps: [] } })
      throw new Error(`Unexpected request: ${path}`)
    })

    renderWithApp(<App />)
    expect(await screen.findByText("Demo Lab")).toBeInTheDocument()
    expect(screen.getByRole("navigation", { name: "Primary navigation" })).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Inbox" })).toBeInTheDocument()
    expect(await screen.findByRole("heading", { name: "Workbench" })).toBeInTheDocument()
    expect(screen.getByText("Inspectable Research")).toBeInTheDocument()
  })

  it("shows dashboard loading and recoverable failure states", async () => {
    let rejectDashboard: ((reason?: unknown) => void) | undefined
    mockApi((path) => {
      if (path.endsWith("/launcher/status")) return jsonResponse({ item: { launcher_enabled: true, switching_enabled: true, selected: { name: "Demo Lab", path: "/workspace" }, recent: [] } })
      if (path.endsWith("/workspace")) return jsonResponse({ name: "Demo Lab", schema_version: "1", package_version: "0.2.0", workspace_path: "/workspace" })
      if (path.endsWith("/diagnostics")) return jsonResponse({ item: { index: { state: "ready" }, warnings: [] } })
      if (path.endsWith("/dashboard")) return new Promise((_resolve, reject) => { rejectDashboard = reject })
      if (path.endsWith("/onboarding")) return jsonResponse({ item: { completed: true, show: false, empty: false, steps: [] } })
      throw new Error(`Unexpected request: ${path}`)
    })

    renderWithApp(<App />)
    expect(await screen.findByText("Loading research state")).toBeInTheDocument()
    rejectDashboard?.(new Error("Dashboard unavailable"))
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Dashboard unavailable"))
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument()
  })
})
