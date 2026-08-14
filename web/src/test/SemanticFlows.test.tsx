import { Route, Routes } from "react-router-dom"
import { screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it } from "vitest"

import { LibraryPage } from "../pages/LibraryPage"
import { ProjectPage } from "../pages/ProjectPage"
import { ResearchAssistantPage } from "../pages/ResearchAssistantPage"
import { SearchPage } from "../pages/SearchPage"
import { jsonResponse, mockApi, project, projectDetail, renderWithApp } from "./test-utils"

const hit = {
  unit_id: "evidence:evidence-1",
  object_id: "evidence-1",
  object_type: "evidence_span",
  title: "Saved evidence",
  excerpt: "Evidence <mark>links</mark> remain inspectable.",
  relative_path: "memory/evidence/evidence-1.yaml",
  navigation_target: "/library?type=evidence&id=evidence-1",
  project_ids: ["project-demo"],
  source_id: "src-1",
  document_id: "doc-1",
  tags: [],
  lexical_rank: 1,
  semantic_rank: 2,
  combined_rank: 1,
  score: 0.03,
}

describe("semantic evidence product flows", () => {
  it("shows retrieval mode, ranks, highlights, and provenance", async () => {
    mockApi((path) => path.includes("/search?")
      ? jsonResponse({ query: "evidence", requested_mode: "hybrid", effective_mode: "hybrid", items: [hit], total: 1, warnings: [], semantic_available: true })
      : Promise.reject(new Error(`Unexpected request: ${path}`)))

    renderWithApp(<SearchPage />, "/search?q=evidence&mode=hybrid")
    expect(await screen.findByText("Saved evidence")).toBeInTheDocument()
    expect(screen.getByText("links", { selector: "mark" })).toBeInTheDocument()
    expect(screen.getByText("combined 1")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: /Saved evidence/ })).toHaveTextContent(
      "memory/evidence/evidence-1.yaml",
    )
  })

  it("makes semantic fallback explicit when embeddings are unavailable", async () => {
    mockApi((path) => path.includes("/search?")
      ? jsonResponse({ query: "evidence", requested_mode: "hybrid", effective_mode: "keyword", items: [hit], total: 1, warnings: ["Semantic retrieval is unavailable; showing keyword results."], semantic_available: false })
      : Promise.reject(new Error(`Unexpected request: ${path}`)))

    renderWithApp(<SearchPage />, "/search?q=evidence&mode=hybrid")
    expect(await screen.findByText("Semantic retrieval is unavailable; showing keyword results.")).toBeInTheDocument()
    expect(screen.getByText(/requested hybrid · effective keyword/)).toBeInTheDocument()
  })

  it("asks a project-scoped question and renders validated citations", async () => {
    const claim = { id: "claim-managed", text: "Evidence links remain inspectable.", status: "hypothesis", support_state: "missing", evidence: [], warnings: [], draft_occurrences: [], managed: true }
    const fetchMock = mockApi((path, init) => {
      if (path.endsWith("/projects") && !init?.method) return jsonResponse({ items: [project], total: 1 })
      if (path.endsWith("/projects/project-demo/claims") && !init?.method) return jsonResponse({ items: [claim], total: 1 })
      if (path.endsWith("/assistant/ask") && init?.method === "POST") return jsonResponse({ item: {
        answer: "The saved evidence supports inspectable provenance.",
        citations: [{ unit_id: hit.unit_id, object_id: hit.object_id, object_type: hit.object_type, excerpt: "Evidence links remain inspectable.", navigation_target: hit.navigation_target }],
        uncertainty: "A human should verify entailment.",
        insufficient_evidence: false,
        retrieval_mode: "hybrid",
        project_id: "project-demo",
      } })
      if (path.endsWith("/claims/claim-managed/evidence") && init?.method === "POST") return jsonResponse({ item: { claim } })
      throw new Error(`Unexpected request: ${path}`)
    })
    const user = userEvent.setup()
    renderWithApp(<ResearchAssistantPage />)

    await screen.findByRole("option", { name: "Inspectable Research" })
    await user.selectOptions(screen.getByLabelText("Project scope"), "project-demo")
    await user.selectOptions(await screen.findByLabelText("Optional claim for cited evidence"), "claim-managed")
    await user.type(screen.getByLabelText("Question"), "What supports provenance?")
    await user.click(screen.getByRole("button", { name: "Ask with evidence" }))
    expect(await screen.findByText("The saved evidence supports inspectable provenance.")).toBeInTheDocument()
    expect(screen.getByText("A human should verify entailment.")).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/assistant/ask",
      expect.objectContaining({ method: "POST" }),
    )
    await user.click(screen.getByRole("button", { name: "Attach to selected claim" }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/projects/project-demo/claims/claim-managed/evidence",
      expect.objectContaining({ method: "POST" }),
    ))
  })

  it("reports insufficient evidence without manufacturing citations", async () => {
    mockApi((path, init) => {
      if (path.endsWith("/projects") && !init?.method) return jsonResponse({ items: [], total: 0 })
      if (path.endsWith("/assistant/ask") && init?.method === "POST") return jsonResponse({ item: {
        answer: "The workspace does not contain enough evidence to answer this question.",
        citations: [],
        uncertainty: "Import or capture relevant evidence before drawing a conclusion.",
        insufficient_evidence: true,
        retrieval_mode: "keyword",
        project_id: null,
      } })
      throw new Error(`Unexpected request: ${path}`)
    })
    const user = userEvent.setup()
    renderWithApp(<ResearchAssistantPage />)
    await user.type(screen.getByLabelText("Question"), "What is not in the workspace?")
    await user.click(screen.getByRole("button", { name: "Ask with evidence" }))
    expect(await screen.findByText("The workspace does not contain enough evidence to answer this question.")).toBeInTheDocument()
    expect(screen.getByText("insufficient evidence")).toBeInTheDocument()
    expect(screen.getByText("No retrieved unit could ground a factual answer.")).toBeInTheDocument()
  })

  it("finds ranked claim evidence and attaches only after review", async () => {
    const claim = { id: "claim-managed", text: "Evidence links remain inspectable.", status: "hypothesis", support_state: "missing", evidence: [], warnings: [], draft_occurrences: [], managed: true }
    const fetchMock = mockApi((path, init) => {
      if (path.endsWith("/projects/project-demo") && !init?.method) return jsonResponse({ item: { ...projectDetail, claims: [claim] } })
      if (path.endsWith("/projects/project-demo/claims") && !init?.method) return jsonResponse({ items: [claim], total: 1 })
      if (path.endsWith("/evidence?project_id=project-demo")) return jsonResponse({ items: [], total: 0 })
      if (path.endsWith("/claims/evidence-suggestions") && init?.method === "POST") return jsonResponse({ items: [{ hit, suggestion: "potentially_supporting", rationale: "Shared substantive terms.", model_generated: false }], total: 1 })
      if (path.endsWith("/claims/claim-managed/evidence") && init?.method === "POST") return jsonResponse({ item: { claim } })
      throw new Error(`Unexpected request: ${path}`)
    })
    const user = userEvent.setup()
    renderWithApp(<Routes><Route path="/projects/:projectId" element={<ProjectPage />} /></Routes>, "/projects/project-demo?tab=claims")

    await user.click(await screen.findByRole("button", { name: "Find evidence" }))
    expect(await screen.findByText("potentially supporting")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Attach reviewed suggestion" }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/projects/project-demo/claims/claim-managed/evidence",
      expect.objectContaining({ method: "POST" }),
    ))
  })

  it("previews candidate claims and requires acceptance", async () => {
    const draft = { id: "outline", title: "Outline", relative_path: "projects/demo/draft/outline.md", format: "md", content_hash: "a".repeat(64), modified_at: "2026-08-06T00:00:00Z" }
    const candidate = { id: "candidate-1", project_id: "project-demo", source_draft: draft.relative_path, start_char: 0, end_char: 32, original_text: "Evidence links remain inspectable.", candidate_text: "Evidence links remain inspectable.", claim_type: "qualitative", extraction_model: "test", extracted_at: "2026-08-06T00:00:00Z" }
    const fetchMock = mockApi((path, init) => {
      if (path.endsWith("/projects/project-demo") && !init?.method) return jsonResponse({ item: { ...projectDetail, paper_workspace: { ...projectDetail.paper_workspace, source_files: [draft], sections: [{ id: "section-outline", title: "Outline", level: 1, relative_path: draft.relative_path, start_char: 0, end_char: 32, content_hash: "b".repeat(64) }] } } })
      if (path.includes("/drafts/file?") && !init?.method) return jsonResponse({ item: { content: candidate.original_text, content_hash: draft.content_hash } })
      if (path.endsWith("/claims/extract") && init?.method === "POST") return jsonResponse({ items: [candidate], total: 1 })
      if (path.endsWith("/claims/accept") && init?.method === "POST") return jsonResponse({ item: { id: "claim-1", text: candidate.candidate_text } })
      throw new Error(`Unexpected request: ${path}`)
    })
    const user = userEvent.setup()
    renderWithApp(<Routes><Route path="/projects/:projectId" element={<ProjectPage />} /></Routes>, "/projects/project-demo?tab=paper")

    await user.click(await screen.findByRole("button", { name: "Extract candidate claims" }))
    expect(await screen.findByText("Nothing becomes canonical until you accept it.")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Accept claim" }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/projects/project-demo/claims/accept",
      expect.objectContaining({ method: "POST" }),
    ))
    await user.click(screen.getByRole("button", { name: "Extract candidate claims" }))
    await screen.findByText("Nothing becomes canonical until you accept it.")
    await user.click(screen.getByRole("button", { name: "Reject" }))
    expect(screen.queryByText("Nothing becomes canonical until you accept it.")).not.toBeInTheDocument()
    expect(fetchMock.mock.calls.filter(([path]) => String(path).endsWith("/claims/accept"))).toHaveLength(1)
  })

  it("compares multiple selected documents in an evidence-cited matrix", async () => {
    const documents = ["doc-1", "doc-2"].map((id) => ({ id, source_id: "src-1", title: id, content_type: "markdown", extraction_status: "succeeded", text_path: `memory/${id}.md`, chunks: [], warnings: [] }))
    mockApi((path, init) => {
      if (path.endsWith("/documents") && !init?.method) return jsonResponse({ items: documents, total: 2 })
      if (path.endsWith("/projects") && !init?.method) return jsonResponse({ items: [project], total: 1 })
      if (path.includes("/documents/doc-1/text")) return jsonResponse({ item: { text: "Method evidence" } })
      if (path.endsWith("/literature/compare") && init?.method === "POST") return jsonResponse({ item: { id: "comparison-1", document_ids: ["doc-1", "doc-2"], fields: ["method"], matrix: { "doc-1": { method: { value: "Method one", citations: [{ unit_id: "document:doc-1:body", object_id: "doc-1", object_type: "document_chunk", excerpt: "Method one", navigation_target: "/library?type=documents&id=doc-1" }], insufficient_evidence: false } }, "doc-2": { method: { value: "Insufficient evidence", citations: [], insufficient_evidence: true } } }, created_at: "2026-08-06T00:00:00Z" } })
      throw new Error(`Unexpected request: ${path}`)
    })
    const user = userEvent.setup()
    renderWithApp(<LibraryPage />)

    await user.click(await screen.findByRole("checkbox", { name: "Select doc-1 for comparison" }))
    await user.click(screen.getByRole("checkbox", { name: "Select doc-2 for comparison" }))
    await user.click(screen.getByRole("button", { name: "Compare 2" }))
    expect(await screen.findByRole("heading", { name: "Literature comparison" })).toBeInTheDocument()
    expect(screen.getByText("Method one")).toBeInTheDocument()
    expect(screen.getByText("Insufficient evidence")).toBeInTheDocument()
  })
})
