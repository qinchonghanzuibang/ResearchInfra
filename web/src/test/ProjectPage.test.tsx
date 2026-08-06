import { Route, Routes } from "react-router-dom"
import { screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it } from "vitest"

import { ProjectPage } from "../pages/ProjectPage"
import { jsonResponse, mockApi, projectDetail, renderWithApp } from "./test-utils"

function renderProject(path = "/projects/project-demo") {
  return renderWithApp(<Routes><Route path="/projects/:projectId" element={<ProjectPage />} /></Routes>, path)
}

describe("project workbench", () => {
  it("renders the editable overview", async () => {
    mockApi((path) => path.endsWith("/projects/project-demo")
      ? jsonResponse({ item: projectDetail })
      : Promise.reject(new Error(`Unexpected request: ${path}`)))
    renderProject()
    expect(await screen.findByRole("heading", { name: "Inspectable Research" })).toBeInTheDocument()
    expect(screen.getByText("Research definition")).toBeInTheDocument()
    expect(screen.getByDisplayValue("How does provenance survive editing?")).toBeInTheDocument()
  })

  it("shows three-pane claims and attaches explicit evidence", async () => {
    const claim = { id: "claim-managed", text: "The result is reproducible.", status: "hypothesis", support_state: "missing", evidence: [], warnings: ["No evidence"], draft_occurrences: [], managed: true }
    const fetchMock = mockApi((path, init) => {
      if (path.endsWith("/projects/project-demo") && !init?.method) return jsonResponse({ item: { ...projectDetail, claims: [claim] } })
      if (path.endsWith("/projects/project-demo/claims") && !init?.method) return jsonResponse({ items: [claim], total: 1 })
      if (path.endsWith("/evidence?project_id=project-demo")) return jsonResponse({ items: [{ id: "evidence-1", source_id: "src-1", document_id: "doc-1", quote: "The stored run has a recorded metric.", tags: [], project_ids: ["project-demo"] }], total: 1 })
      if (path.endsWith("/claims/claim-managed/evidence") && init?.method === "POST") return jsonResponse({ item: { claim } })
      throw new Error(`Unexpected request: ${path}`)
    })
    const user = userEvent.setup()
    renderProject("/projects/project-demo?tab=claims")

    expect(await screen.findByRole("heading", { name: "The result is reproducible." })).toBeInTheDocument()
    expect(screen.getByText("Missing evidence link")).toBeInTheDocument()
    await user.click(await screen.findByRole("button", { name: "Attach" }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/projects/project-demo/claims/claim-managed/evidence",
      expect.objectContaining({ method: "POST" }),
    ))
  })

  it("surfaces optimistic draft conflicts with a reload action", async () => {
    const draft = { id: "outline", title: "Outline", relative_path: "projects/demo/draft/outline.md", format: "md", content_hash: "a".repeat(64), modified_at: "2026-08-06T00:00:00Z" }
    mockApi((path, init) => {
      if (path.endsWith("/projects/project-demo") && !init?.method) return jsonResponse({ item: { ...projectDetail, drafts: [draft] } })
      if (path.includes("/drafts/file?") && !init?.method) return jsonResponse({ item: { content: "# Original", content_hash: "a".repeat(64) } })
      if (path.includes("/drafts/file?") && init?.method === "PUT") return jsonResponse({ error: { code: "edit_conflict", message: "The file changed outside the workbench.", details: {} } }, 409)
      throw new Error(`Unexpected request: ${path}`)
    })
    const user = userEvent.setup()
    renderProject("/projects/project-demo?tab=draft")

    const editor = await screen.findByRole("textbox", { name: "Draft editor" })
    await user.clear(editor)
    await user.type(editor, "# Revised")
    await user.click(screen.getByRole("button", { name: "Save" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("External edit conflict")
    expect(screen.getByRole("button", { name: "Reload external version" })).toBeInTheDocument()
  })
})
