import { fireEvent, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it } from "vitest"

import { SettingsPage } from "../pages/SettingsPage"
import { jsonResponse, mockApi, renderWithApp } from "./test-utils"

const settings = {
  name: "Demo", workspace_path: "/workspace", schema_version: "0.2", package_version: "0.2.0",
  model_providers: [{ id: "openai-compatible", provider: "openai-compatible", model: "demo", enabled: true, capabilities: ["chat", "embeddings"] }],
  agent_backends: [{ id: "manual", backend: "manual", available: true, configured: true }],
  diagnostics: { index: { document_count: 12, fts_enabled: true, fresh: true, state: "ready" }, semantic_index: { embedded_units: 0, unit_count: 12, provider: null, model: null, semantic_state: "unavailable", warnings: [] }, latex: { latexmk: false, pdflatex: false }, watcher: { running: true }, warnings: [] },
}

const plugin = {
  id: "reference-importer", name: "Reference importer", version: "1.0.0", api_version: "1.0",
  extension_types: ["importer"], capabilities: ["preview"], compatibility: "compatible",
  state: "enabled", enabled: true, config_schema: { type: "object" },
  configuration: { workspace: {}, user: {}, secret_environment: {} },
}

function platformResponse(path: string, init?: RequestInit) {
  if (path.endsWith("/settings")) return jsonResponse({ item: settings })
  if (path.endsWith("/remote-profiles")) return jsonResponse({ items: [], total: 0 })
  if (path.endsWith("/plugins") && !init?.method) return jsonResponse({ items: [plugin], total: 1 })
  if (path.endsWith("/doctor")) return jsonResponse({ item: { status: "warning", mutated: false, counts: { healthy: 4, warning: 1, error: 0, unavailable: 2 }, findings: [{ severity: "warning", code: "stale_index", message: "Index is stale." }] } })
  if (path.endsWith("/migrations/preview")) return jsonResponse({ item: { current_schema: "0.1", target_schema: "0.2", status: "migration_available", steps: [{ from: "0.1", to: "0.2" }] } })
  return null
}

describe("settings platform management", () => {
  it("shows provider and plugin readiness without credential values", async () => {
    mockApi((path, init) => platformResponse(path, init) || Promise.reject(new Error(`Unexpected request: ${path}`)))
    renderWithApp(<SettingsPage />)
    expect(await screen.findByText("credentials hidden")).toBeInTheDocument()
    expect(screen.queryByText(/sk-live-do-not-show/i)).not.toBeInTheDocument()
    expect(screen.getByText("12 indexed records")).toBeInTheDocument()
    expect(screen.getByText("0 of 12 units embedded")).toBeInTheDocument()
    expect(screen.getByText("Reference importer")).toBeInTheDocument()
    expect(screen.getByText("stale_index")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Rebuild embeddings" })).toBeDisabled()
  })

  it("drives plugin configuration, migration, backup, and restore flows", async () => {
    const fetchMock = mockApi((path, init) => {
      const common = platformResponse(path, init)
      if (common) return common
      if (path.endsWith("/plugins/reference-importer/disable") && init?.method === "POST") return jsonResponse({ item: { ...plugin, state: "disabled", enabled: false } })
      if (path.endsWith("/plugins/reference-importer/test") && init?.method === "POST") return jsonResponse({ item: { ...plugin, state: "ready" } })
      if (path.endsWith("/plugins/reference-importer/config") && init?.method === "PUT") return jsonResponse({ item: plugin })
      if (path.endsWith("/migrations") && init?.method === "POST") return jsonResponse({ item: { status: "completed" } })
      if (path.endsWith("/backups") && init?.method === "POST") return jsonResponse({ item: { files: [{ path: "workspace.yaml" }] } })
      if (path.endsWith("/restore/preview") && init?.method === "POST") return jsonResponse({ item: { conflict_count: 0, file_count: 1 } })
      if (path.endsWith("/restore") && init?.method === "POST") return jsonResponse({ item: { status: "restored" } })
      return Promise.reject(new Error(`Unexpected request: ${path}`))
    })
    const user = userEvent.setup()
    renderWithApp(<SettingsPage />)

    await user.click(await screen.findByRole("button", { name: "Disable" }))
    await user.click(screen.getByRole("button", { name: "Test" }))
    await user.click(screen.getByText("Configuration & diagnostics"))
    fireEvent.change(screen.getByLabelText("Reference importer workspace configuration"), { target: { value: '{"mode":"preview"}' } })
    await user.click(screen.getByRole("button", { name: "Save configuration" }))
    await user.click(screen.getByRole("button", { name: "Back up and migrate" }))

    await user.type(screen.getByLabelText("Backup archive path"), "/tmp/workspace.zip")
    await user.click(screen.getByRole("button", { name: "Create verified backup" }))
    await user.type(screen.getByLabelText("Restore archive"), "/tmp/workspace.zip")
    await user.type(screen.getByLabelText("Restore destination"), "/tmp/restored")
    await user.click(screen.getByRole("button", { name: "Preview conflicts" }))
    await user.click(await screen.findByRole("button", { name: "Restore verified backup" }))

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith("/api/v1/plugins/reference-importer/config", expect.objectContaining({ method: "PUT" }))
      expect(fetchMock).toHaveBeenCalledWith("/api/v1/migrations", expect.objectContaining({ method: "POST" }))
      expect(fetchMock).toHaveBeenCalledWith("/api/v1/backups", expect.objectContaining({ method: "POST" }))
      expect(fetchMock).toHaveBeenCalledWith("/api/v1/restore", expect.objectContaining({ method: "POST" }))
    })
  })
})
