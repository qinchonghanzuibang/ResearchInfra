import { screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it } from "vitest"

import { ImportPage } from "../pages/ImportPage"
import type { ImportBatch } from "../types"
import { jsonResponse, mockApi, renderWithApp } from "./test-utils"

const preview: ImportBatch = {
  id: "import-1",
  created_at: "2026-08-06T00:00:00Z",
  updated_at: "2026-08-06T00:00:00Z",
  input_type: "files",
  status: "preview",
  source_descriptor: "1 uploaded file",
  warnings: [], error: undefined,
  candidate_count: 1, imported_count: 0, skipped_count: 0, duplicate_count: 1, failed_count: 0,
  items: [{
    status: "preview", operation: undefined, warnings: [], retry_count: 0, retryable: false,
    candidate: {
      id: "candidate-1", selected: true, title: "Draft title", authors: ["Ada Lovelace"], year: 2024,
      source_type: "paper", doi: "10.1000/demo", keywords: [], tags: [], attachment_available: true,
      upload_name: "paper.pdf", warnings: [], duplicate_action: "skip",
      duplicate: { source_id: "src-existing", confidence: "high", reasons: ["Identical SHA-256 file content"], compared_identifiers: { sha256: "abc" } },
    },
  }],
}

describe("Import Hub", () => {
  it("uploads files, previews duplicates, corrects metadata and commits", async () => {
    const user = userEvent.setup()
    const patches: unknown[] = []
    mockApi((path, init) => {
      if (path.endsWith("/imports/batches")) return jsonResponse({ items: [], total: 0 })
      if (path.endsWith("/projects")) return jsonResponse({ items: [], total: 0 })
      if (path.endsWith("/imports/upload")) {
        expect(init?.body).toBeInstanceOf(FormData)
        expect((init?.headers as Record<string, string> | undefined)?.["Content-Type"]).toBeUndefined()
        return jsonResponse({ item: preview }, 201)
      }
      if (path.includes("/candidates/")) {
        patches.push(JSON.parse(String(init?.body)))
        return jsonResponse({ item: preview })
      }
      if (path.endsWith("/commit")) return jsonResponse({ item: { ...preview, status: "completed", imported_count: 0, skipped_count: 1, items: preview.items.map((item) => ({ ...item, status: "skipped", operation: "Skipped duplicate", source_id: "src-existing" })) } }, 202)
      throw new Error(`Unexpected request: ${path}`)
    })
    renderWithApp(<ImportPage />, "/import")
    const input = await screen.findByLabelText("Choose import files")
    await user.upload(input, new File(["pdf"], "paper.pdf", { type: "application/pdf" }))
    expect((await screen.findAllByText("Draft title")).length).toBeGreaterThan(0)
    expect(screen.getByText("Identical SHA-256 file content")).toBeInTheDocument()
    const title = screen.getByLabelText("Title")
    await user.clear(title)
    await user.type(title, "Corrected title")
    await user.tab()
    await user.selectOptions(screen.getByLabelText("Duplicate decision"), "distinct")
    await waitFor(() => expect(patches).toContainEqual({ title: "Corrected title" }))
    expect(patches).toContainEqual({ duplicate_action: "distinct" })
    await user.click(screen.getByRole("button", { name: /Import 1 selected/ }))
    expect(await screen.findByRole("heading", { name: "0 sources imported" })).toBeInTheDocument()
    expect(screen.getByText("Skipped duplicate")).toBeInTheDocument()
  })

  it("renders analysis errors and retryable recent batches", async () => {
    const user = userEvent.setup()
    const failed = { ...preview, status: "failed", failed_count: 1, duplicate_count: 0, items: preview.items.map((item) => ({ ...item, status: "failed", retryable: true, error: "Safe parse failure", candidate: { ...item.candidate, duplicate: undefined } })) }
    mockApi((path) => {
      if (path.endsWith("/imports/batches")) return jsonResponse({ items: [failed], total: 1 })
      if (path.endsWith("/projects")) return jsonResponse({ items: [], total: 0 })
      if (path.endsWith("/imports/bibliography")) return jsonResponse({ error: { code: "invalid_import", message: "Malformed BibTeX." } }, 400)
      if (path.includes("/retry")) return jsonResponse({ item: { ...failed, status: "queued" } }, 202)
      throw new Error(`Unexpected request: ${path}`)
    })
    renderWithApp(<ImportPage />, "/import")
    await user.click(await screen.findByRole("button", { name: /1 uploaded file/ }))
    expect(await screen.findByText("Safe parse failure")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument()
  })
})
