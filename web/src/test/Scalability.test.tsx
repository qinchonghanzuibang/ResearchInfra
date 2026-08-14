import { Route, Routes } from "react-router-dom"
import { screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it } from "vitest"

import { AgentsPage } from "../pages/AgentsPage"
import { LibraryPage } from "../pages/LibraryPage"
import { ProjectPage } from "../pages/ProjectPage"
import { jsonResponse, mockApi, project, projectDetail, renderWithApp } from "./test-utils"

describe("large collection rendering", () => {
  it("paginates the Library instead of mounting every record", async () => {
    const documents = Array.from({ length: 250 }, (_, index) => ({
      id: `doc-${index}`, source_id: `src-${index}`, title: `Document ${index}`,
      content_type: "text", extraction_status: "succeeded", chunks: [], sections: [], warnings: [],
    }))
    mockApi((path) => {
      if (path.endsWith("/documents")) return jsonResponse({ items: documents, total: documents.length })
      if (path.endsWith("/projects")) return jsonResponse({ items: [], total: 0 })
      if (path.endsWith("/documents/doc-0/text")) return jsonResponse({ item: { text: "Fixture text" } })
      return Promise.reject(new Error(`Unexpected request: ${path}`))
    })
    const user = userEvent.setup()
    renderWithApp(<LibraryPage />, "/library?type=documents")

    const list = await screen.findByTestId("paginated-library")
    expect(list.querySelectorAll(".object-row")).toHaveLength(100)
    await user.click(screen.getByRole("button", { name: /Load 100 more/ }))
    expect(list.querySelectorAll(".object-row")).toHaveLength(200)
  })

  it("paginates the agent queue", async () => {
    const tasks = Array.from({ length: 250 }, (_, index) => ({
      id: `task-${index}`, project_id: project.id, title: `Task ${index}`, task_type: "analysis",
      status: "queued", backend: "manual", priority: 50, owner: "researcher", prompt: "Review only",
      dependency_ids: [], child_task_ids: [], context_files: [], expected_outputs: [], constraints: [],
      safe_commands: [], verification_commands: [], verification_policy: {}, approval_policy: {},
      budget: { max_attempts: 1, timeout_seconds: 30 }, outputs: {}, attempts: [], patches: [], approvals: [], events: [],
      backend_ready: true, requires_human_approval: true, created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z",
    }))
    mockApi((path) => {
      if (path.endsWith("/agents")) return jsonResponse({ items: tasks, total: tasks.length })
      if (path.endsWith("/agent-approvals")) return jsonResponse({ items: [], total: 0 })
      if (path.endsWith("/agent-backends")) return jsonResponse({ items: [], total: 0 })
      if (path.endsWith("/agent-task-templates")) return jsonResponse({ items: [], total: 0 })
      if (path.endsWith("/projects")) return jsonResponse({ items: [project], total: 1 })
      return Promise.reject(new Error(`Unexpected request: ${path}`))
    })
    const user = userEvent.setup()
    renderWithApp(<AgentsPage />, "/agents")

    const queue = await screen.findByTestId("paginated-agent-queue")
    expect(queue.querySelectorAll(".agent-queue-row")).toHaveLength(100)
    await user.click(screen.getByRole("button", { name: /Load 100 more/ }))
    expect(queue.querySelectorAll(".agent-queue-row")).toHaveLength(200)
  })

  it("bounds run rows and claim rows with explicit continuation", async () => {
    const runs = Array.from({ length: 450 }, (_, index) => ({
      id: `run-${index}`, experiment_id: "experiment-demo", status: "completed", metrics: { score: index },
      configuration: {}, runtime_environment: {}, artifact_manifest: [], metric_series: [],
    }))
    const claims = Array.from({ length: 250 }, (_, index) => ({
      id: `claim-${index}`, text: `Claim ${index}`, status: "hypothesis", support_state: "missing",
      evidence: [], warnings: [], draft_occurrences: [], managed: true,
    }))
    const detail = { ...projectDetail, runs, claims }
    mockApi((path) => {
      if (path.endsWith("/projects/project-demo")) return jsonResponse({ item: detail })
      if (path.endsWith("/projects/project-demo/claims")) return jsonResponse({ items: claims, total: claims.length })
      if (path.endsWith("/evidence?project_id=project-demo")) return jsonResponse({ items: [], total: 0 })
      return Promise.reject(new Error(`Unexpected request: ${path}`))
    })
    const user = userEvent.setup()
    const rendered = renderWithApp(
      <Routes><Route path="/projects/:projectId" element={<ProjectPage />} /></Routes>,
      "/projects/project-demo?tab=experiments",
    )

    expect(await screen.findByRole("button", { name: /Load 200 more runs/ })).toBeInTheDocument()
    expect(rendered.container.querySelectorAll("tbody tr")).toHaveLength(200)
    await user.click(screen.getByRole("button", { name: /Load 200 more runs/ }))
    expect(rendered.container.querySelectorAll("tbody tr")).toHaveLength(400)

    await user.click(screen.getByRole("tab", { name: "claims" }))
    const claimList = await screen.findByTestId("paginated-claims")
    await waitFor(() => expect(claimList.querySelectorAll(".claim-row")).toHaveLength(100))
    await user.click(screen.getByRole("button", { name: /Load 100 more claims/ }))
    expect(claimList.querySelectorAll(".claim-row")).toHaveLength(200)
  })
})
