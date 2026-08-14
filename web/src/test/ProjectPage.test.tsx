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

  it("renders run provenance, guarded launch, comparison, analysis, and coverage", async () => {
    const run = {
      id: "run-seed-1", project_id: "project-demo", experiment_id: "experiment-demo", name: "Seed 1", status: "completed", seed: 1,
      created_at: "2026-08-06T00:00:00Z", started_at: "2026-08-06T00:00:01Z", duration_seconds: 2.4,
      metrics: { accuracy: 0.81 }, metric_series: [{ name: "accuracy", value: 0.81, step: 1 }],
      git: { head_sha: "1234567890abcdef", dirty: true }, configuration: { seed: 1, config_family: "treatment" },
      runtime_environment: { hostname: "gpu-a", gpu_models: ["A100"], conda_environment: "remote-exp" },
      execution: { backend: "slurm", profile_id: "lab", host: "gpu-cluster", commit_mismatch: true, connection_status: "connected", last_reconciled_at: "2026-08-06T00:00:03Z", remote_run_directory: "/runs/run-seed-1" },
      scheduler: { backend: "slurm", scheduler: "slurm", job_id: "42" },
      artifact_manifest: [{ id: "artifact-1", role: "checkpoint", remote_path: "/runs/run-seed-1/model.pt", size_bytes: 1024, synchronization_state: "available_remote" }],
    }
    const detail = {
      ...projectDetail,
      experiments: [{ id: "experiment-demo", title: "Remote seeds", status: "active", run_count: 1, question: "Does it work?", hypothesis: "It improves accuracy.", datasets: ["tiny"], metrics: ["accuracy"], baselines: ["base"], ablations: ["no-aug"], risks: [] }],
      runs: [run],
      coverage: { planned_baselines: ["base"], completed_baselines: [], missing_baselines: ["base"], planned_ablations: ["no-aug"], completed_ablations: ["no-aug"], missing_ablations: [], seed_coverage: { treatment: { completed: [1], missing: [2, 3] } }, failed_runs: [], interrupted_runs: [] },
      analyses: [{ id: "analysis-1", title: "Accuracy aggregate", metric: "accuracy", run_ids: ["run-seed-1"], aggregates: { all: { count: 1, mean: 0.81 } }, stale: false, stale_reasons: [] }],
    }
    mockApi((path) => path.endsWith("/remote-profiles")
      ? jsonResponse({ items: [{ id: "lab", name: "GPU Lab", host: "gpu-cluster", scheduler: "slurm", remote_repository_root: "/repo", conda_environment: "remote-exp" }], total: 1 })
      : path.endsWith("/projects/project-demo") ? jsonResponse({ item: detail }) : Promise.reject(new Error(`Unexpected request: ${path}`)))
    const user = userEvent.setup()
    renderProject("/projects/project-demo?tab=experiments")

    expect(await screen.findByText("Seed 1")).toBeInTheDocument()
    expect(screen.getByText("12345678")).toBeInTheDocument()
    expect(screen.getByText("Local / remote commit mismatch")).toBeInTheDocument()
    expect(screen.getByText("A100")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "launch" }))
    expect(await screen.findByText("GPU Lab · gpu-cluster · slurm")).toBeInTheDocument()
    const submit = screen.getByRole("button", { name: "Submit remote run" })
    expect(submit).toBeDisabled()
    await user.click(screen.getByRole("checkbox", { name: /I reviewed the argv/ }))
    expect(submit).toBeDisabled()
    await user.selectOptions(screen.getByLabelText("Remote profile"), "lab")
    expect(submit).toBeEnabled()
    await user.click(screen.getByRole("button", { name: "coverage" }))
    expect(screen.getByText("missing 2, 3")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "analysis" }))
    expect(screen.getByText("Accuracy aggregate")).toBeInTheDocument()
  })

  it("shows table and figure provenance with stale warnings", async () => {
    const provenance = { id: "table-1", title: "Accuracy table", path: "tables/accuracy.md", analysis_id: "analysis-1", source_run_ids: ["run-seed-1"], source_fingerprint: "a".repeat(64), stale: true, stale_reasons: ["Input run changed"], warnings: [], cell_provenance: { "row:accuracy": { contributing_run_ids: ["run-seed-1"] } } }
    mockApi((path) => path.endsWith("/projects/project-demo") ? jsonResponse({ item: { ...projectDetail, stale_state: { ...projectDetail.stale_state, warning: "Evidence changed — verification required." }, results: { metrics: [], tables: [provenance], figures: [{ ...provenance, id: "figure-1", title: "Accuracy figure", path: "figures/accuracy.png", cell_provenance: null }] } } }) : Promise.reject(new Error(`Unexpected request: ${path}`)))
    renderProject("/projects/project-demo?tab=results")
    expect(await screen.findByText("Evidence changed — verification required.")).toBeInTheDocument()
    expect(screen.getAllByText("analysis-1")).toHaveLength(2)
    expect(screen.getAllByText("Input run changed")).toHaveLength(2)
    expect(screen.getByText("Cell provenance")).toBeInTheDocument()
  })
})
