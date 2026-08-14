import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { AgentsPage } from "../pages/AgentsPage"
import type { AgentTask } from "../types"
import { jsonResponse, mockApi, project, renderWithApp } from "./test-utils"

const baseTask: AgentTask = {
  id: "task-analysis-001",
  project_id: project.id,
  title: "Analyze verified runs",
  task_type: "analysis",
  status: "needs_review",
  backend: "fake",
  priority: 70,
  owner: "researcher",
  prompt: "Compare only canonical run results.",
  dependency_ids: [],
  child_task_ids: ["task-writing-002"],
  context_files: ["projects/demo/project.yaml"],
  context_bundle: {
    id: "context-001",
    fingerprint: "a".repeat(64),
    files: [{ relative_path: "projects/demo/project.yaml", sha256: "b".repeat(64), redacted: false }],
    objects: [{ object_id: project.id, object_type: "project", provenance: "projects/demo/project.yaml" }],
    provenance: ["project:project-demo from projects/demo/project.yaml"],
    redactions: [],
  },
  expected_outputs: ["Reviewed structured proposal"],
  constraints: ["Do not fabricate metrics."],
  safe_commands: [],
  verification_commands: ["python -m pytest tests/test_analysis.py"],
  verification_policy: { require_all: true },
  approval_policy: { before_execution: true, before_claim_acceptance: true },
  budget: { max_attempts: 2, timeout_seconds: 300 },
  outputs: { claim_candidate: { text: "Canonical runs support the bounded result." } },
  attempts: [{ id: "attempt-001", task_id: "task-analysis-001", number: 1, backend: "fake", backend_version: "test-1", status: "completed", context_bundle_id: "context-001", context_fingerprint: "a".repeat(64), prompt_fingerprint: "c".repeat(64), log_path: "projects/demo/agents/logs/attempt-001.log", verification_report_id: "verification-001", verification_report: { id: "verification-001", passed: true, fingerprint: "9".repeat(64), results: [{ id: "check-001", kind: "unit_test", label: "Focused analysis tests", passed: true, status: "passed", command: ["python", "-m", "pytest"], exit_code: 0 }] }, duration_seconds: 0.4, created_at: "2026-08-14T00:00:00Z" }],
  patches: [{ id: "patch-001", task_id: "task-analysis-001", attempt_id: "attempt-001", repository: "repositories/demo", task_branch: "researchinfra/task-analysis-001", base_sha: "d".repeat(40), files: [{ path: "analysis.py", additions: 3, deletions: 1 }], additions: 3, deletions: 1, diff_hash: "e".repeat(64), status: "proposed" }],
  approvals: [],
  events: [{ id: "event-001", sequence: 1, task_id: "task-analysis-001", attempt_id: "attempt-001", type: "verification", message: "Verification passed.", metadata: {}, created_at: "2026-08-14T00:00:01Z" }],
  backend_readiness: { backend: "fake", available: true, configured: true, capabilities: ["read", "edit"], version: "test-1", message: "Deterministic test backend ready." },
  backend_ready: true,
  current_attempt_id: "attempt-001",
  requires_human_approval: true,
  created_at: "2026-08-14T00:00:00Z",
  updated_at: "2026-08-14T00:00:01Z",
}

const runningTask: AgentTask = {
  ...baseTask,
  id: "task-writing-002",
  title: "Draft bounded discussion",
  task_type: "writing",
  status: "running",
  dependency_ids: [baseTask.id],
  child_task_ids: [],
  attempts: [{ ...baseTask.attempts[0], id: "attempt-002", task_id: "task-writing-002", status: "running", log_path: undefined }],
  patches: [],
  context_bundle: undefined,
  events: [{ ...baseTask.events[0], id: "event-002", task_id: "task-writing-002", type: "status", message: "Agent backend is executing." }],
}

const approval = {
  id: "approval-claim-001",
  task_id: baseTask.id,
  attempt_id: "attempt-001",
  kind: "claim",
  status: "pending",
  payload_hash: "f".repeat(64),
  policy: "Claim candidates remain hypotheses until accepted.",
  requested_at: "2026-08-14T00:00:02Z",
}

function installAgentApi() {
  return mockApi((path, init) => {
    if (path.endsWith("/agent-task-templates")) return jsonResponse({ items: [{ id: "write-tests", title: "Add focused tests", task_type: "coding", prompt: "Add focused deterministic tests.", expected_outputs: ["A reviewable test patch"], capability_requirements: ["read_files", "edit_files", "git"] }], total: 1 })
    if (init?.method === "POST" && path.endsWith("/agents")) return jsonResponse({ item: { ...baseTask, id: "task-created", title: "New bounded task" } }, 201)
    if (path.endsWith("/agents")) return jsonResponse({ items: [baseTask, runningTask], total: 2 })
    if (path.endsWith("/agent-approvals")) return jsonResponse({ items: [approval], total: 1 })
    if (path.endsWith("/agent-backends")) return jsonResponse({ items: [baseTask.backend_readiness, { backend: "codex", available: true, configured: false, capabilities: ["read", "edit"], message: "Enable in workspace config." }], total: 2 })
    if (path.endsWith("/projects")) return jsonResponse({ items: [project], total: 1 })
    if (path.endsWith("/attempt-001/log")) return jsonResponse({ content: "stdout\nverified result" })
    if (path.endsWith("/patch-001/diff")) return Promise.resolve({ ok: true, status: 200, text: async () => "diff --git a/analysis.py b/analysis.py\n+verified = True" } as Response)
    if (init?.method === "POST" && path.includes("/claim/accept")) return jsonResponse({ item: { id: "claim-accepted" } })
    if (init?.method === "POST" && path.endsWith("/cancel")) return jsonResponse({ item: { ...runningTask, status: "cancelled" } })
    throw new Error(`Unexpected request: ${path}`)
  })
}

describe("agent orchestration workbench", () => {
  beforeEach(() => {
    vi.unstubAllGlobals()
  })

  it("shows queue, context provenance, live execution, verification, logs, and patch review", async () => {
    installAgentApi()
    const user = userEvent.setup()
    renderWithApp(<AgentsPage />)

    expect(await screen.findByRole("heading", { name: "Agent Workspace" })).toBeInTheDocument()
    expect(await screen.findByRole("region", { name: "Agent task queue" })).toHaveTextContent("Analyze verified runs")
    expect(screen.getByRole("tab", { name: "overview" })).toHaveAttribute("aria-selected", "true")

    await user.click(screen.getByRole("tab", { name: "context" }))
    expect(screen.getByText("Immutable context bundle")).toBeInTheDocument()
    expect(screen.getAllByText(/project:project-demo/)).toHaveLength(2)

    await user.click(screen.getByRole("tab", { name: "execution" }))
    expect(screen.getByText("Latest state: needs_review")).toBeInTheDocument()
    expect(screen.getByText("Focused analysis tests")).toBeInTheDocument()
    expect(screen.getByText("Structured agent output")).toBeInTheDocument()
    expect(screen.getByText(/claim_candidate/)).toBeInTheDocument()
    expect(await screen.findByText(/verified result/)).toBeInTheDocument()
    expect(screen.getByText(/Verification passed\./)).toBeInTheDocument()

    await user.click(screen.getByRole("tab", { name: "patch" }))
    expect(await screen.findByText(/diff --git/)).toBeInTheDocument()
    expect(screen.getByText("analysis.py")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /Accept patch/ })).toBeDisabled()
  })

  it("visualizes dependencies and exposes cancellation, history, and handoff controls", async () => {
    const fetchMock = installAgentApi()
    const user = userEvent.setup()
    renderWithApp(<AgentsPage />)
    await screen.findAllByText("Analyze verified runs")

    await user.click(screen.getByRole("button", { name: "DAG" }))
    expect(screen.getByRole("heading", { name: "Task dependency graph" })).toBeInTheDocument()
    expect(screen.getByText("scheduling is dependency-aware", { exact: false })).toBeInTheDocument()

    await user.selectOptions(screen.getByLabelText("Focus DAG task"), runningTask.id)
    const confirmation = screen.getByLabelText("I reviewed the task context and consequential action")
    await user.click(confirmation)
    await user.click(screen.getByRole("button", { name: "Cancel" }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining("/task-writing-002/cancel"), expect.objectContaining({ method: "POST" })))
    expect(screen.getByRole("heading", { name: "Structured handoff" })).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "History" }))
    expect(screen.getByRole("heading", { name: "Task and attempt history" })).toBeInTheDocument()
    expect(screen.getByText("Prior attempts stay attributable; retry never overwrites history.")).toBeInTheDocument()
  })

  it("creates a typed task with backend, dependency, context, verification, and budget choices", async () => {
    const fetchMock = installAgentApi()
    const user = userEvent.setup()
    renderWithApp(<AgentsPage />)
    await screen.findAllByText("Analyze verified runs")
    await user.click(screen.getByRole("button", { name: "Create task" }))

    const dialog = screen.getByRole("dialog", { name: "Create bounded agent task" })
    await user.selectOptions(within(dialog).getByLabelText("Task type"), "coding")
    await user.type(within(dialog).getByLabelText("Title"), "New bounded task")
    await user.type(within(dialog).getByLabelText("Repository path"), "repositories/demo")
    await user.type(within(dialog).getByLabelText("Instructions"), "Change only the declared test file.")
    await user.click(within(dialog).getByLabelText(/Analyze verified runs/))
    await user.type(within(dialog).getByPlaceholderText("Optional workspace-relative files, one per line"), "projects/demo/project.yaml")
    await user.type(within(dialog).getByLabelText(/Verification command/), "python -m pytest")
    await user.click(within(dialog).getByRole("button", { name: "Create task" }))

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([path, init]) => String(path).endsWith("/projects/project-demo/agents") && init?.method === "POST")
      expect(call).toBeDefined()
      const payload = JSON.parse(String(call?.[1]?.body))
      expect(payload).toMatchObject({ task_type: "coding", backend: "fake", dependency_ids: [baseTask.id], repository_scope: { relative_path: "repositories/demo" }, budget: { max_attempts: 2 } })
      expect(payload.context_selection.relative_paths).toEqual(["projects/demo/project.yaml"])
      expect(payload.verification_policy.commands).toEqual([["python", "-m", "pytest"]])
    })
  })

  it("centralizes hash-bound approvals and accepts a claim only after confirmation", async () => {
    const fetchMock = installAgentApi()
    const user = userEvent.setup()
    renderWithApp(<AgentsPage />)
    await screen.findAllByText("Analyze verified runs")
    await user.click(screen.getByRole("button", { name: /Approval inbox/ }))
    expect(screen.getByText("Claim candidates remain hypotheses until accepted.")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled()
    await user.click(screen.getByLabelText("I reviewed the selected payload hashes"))
    await user.click(screen.getByRole("button", { name: "Approve" }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining("/claim/accept"), expect.objectContaining({ method: "POST" })))
    const call = fetchMock.mock.calls.find(([path]) => String(path).includes("/claim/accept"))
    expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({ approval_id: approval.id, expected_hash: approval.payload_hash, confirmed: true })
  })
})
