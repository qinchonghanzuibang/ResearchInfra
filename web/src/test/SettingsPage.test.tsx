import { screen } from "@testing-library/react"
import { describe, expect, it } from "vitest"

import { SettingsPage } from "../pages/SettingsPage"
import { jsonResponse, mockApi, renderWithApp } from "./test-utils"

describe("settings redaction", () => {
  it("shows readiness without credential values", async () => {
    mockApi((path) => path.endsWith("/remote-profiles") ? jsonResponse({ items: [], total: 0 }) : path.endsWith("/settings") ? jsonResponse({ item: {
      name: "Demo", workspace_path: "/workspace", schema_version: "1", package_version: "0.1.0",
      model_providers: [{ id: "openai-compatible", provider: "openai", model: "demo", enabled: true }],
      agent_backends: [{ id: "manual", backend: "manual", enabled: true, configured: true }],
      diagnostics: { index: { document_count: 12, fts_enabled: true, fresh: true, state: "ready" }, semantic_index: { embedded_units: 0, unit_count: 12, provider: null, model: null, semantic_state: "unavailable", warnings: [] }, latex: { latexmk: false, pdflatex: false }, watcher: { running: true }, warnings: [] },
    } }) : Promise.reject(new Error(`Unexpected request: ${path}`)))
    renderWithApp(<SettingsPage />)
    expect(await screen.findByText("credentials hidden")).toBeInTheDocument()
    expect(screen.queryByText(/api[_ -]?key/i)).not.toBeInTheDocument()
    expect(screen.getByText("12 indexed records")).toBeInTheDocument()
    expect(screen.getByText("0 of 12 units embedded")).toBeInTheDocument()
    expect(screen.getByText("unavailable")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Rebuild embeddings" })).toBeDisabled()
  })
})
