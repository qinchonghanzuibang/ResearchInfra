import AxeBuilder from "@axe-core/playwright"
import { expect, test } from "@playwright/test"

const root = "/tmp/researchinfra-playwright"
const workspace = `${root}/agent-workspace`
const projectId = "project-evidence-loop"

async function expectAccessible(page: import("@playwright/test").Page) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
  expect(
    results.violations.filter((item) => ["serious", "critical"].includes(item.impact ?? "")),
  ).toEqual([])
}

async function taskState(page: import("@playwright/test").Page, taskId: string) {
  const response = await page.request.get(`/api/v1/projects/${projectId}/agents/${taskId}`)
  expect(response.ok()).toBeTruthy()
  return (await response.json()).item.status as string
}

test("creates, approves, runs, reviews, cancels, retries, and hands off agent work", async ({ page }) => {
  test.setTimeout(90_000)
  await page.request.post("/api/v1/launcher/switch")
  await page.goto("/")
  await page.getByLabel("Workspace path").fill(workspace)
  await page.getByRole("button", { name: "Open workspace" }).click()
  await expect(page.getByRole("heading", { name: "Workbench" })).toBeVisible()

  await page.goto("/agents")
  await expect(page.getByRole("heading", { name: "Agent Workspace" })).toBeVisible()
  await page.getByRole("button", { name: "Create task" }).click()
  const composer = page.getByRole("dialog", { name: "Create bounded agent task" })
  await composer.getByLabel("Project").selectOption(projectId)
  await composer.getByLabel("Task type").selectOption("analysis")
  await composer.getByLabel("Title").fill("Browser bounded analysis")
  await composer.getByLabel("Backend").selectOption("fake")
  await composer.getByLabel("Instructions").fill("Return a deterministic proposal for review.")
  await composer.getByRole("button", { name: "Create task" }).click()
  await expect(page.getByText("Browser bounded analysis").first()).toBeVisible()

  const taskCollection = await (await page.request.get("/api/v1/agents")).json()
  const taskId = taskCollection.items.find(
    (item: { title: string }) => item.title === "Browser bounded analysis",
  ).id as string

  await page.getByRole("button", { name: /Approval inbox/ }).click()
  const approval = page.locator(".approval-grid article").filter({ hasText: "Browser bounded analysis" })
  await approval.getByRole("button", { name: "Inspect" }).click()
  await page.getByRole("button", { name: /Approval inbox/ }).click()
  await page.getByLabel("I reviewed the selected payload hashes").check()
  await approval.getByRole("button", { name: "Approve" }).click()
  await expect.poll(() => taskState(page, taskId)).toBe("ready")

  await page.getByRole("button", { name: "Queue" }).click()
  await page.getByText("Browser bounded analysis").first().click()
  await page.getByLabel("I reviewed the task context and consequential action").check()
  await page.getByRole("button", { name: "Run", exact: true }).click()
  await expect.poll(() => taskState(page, taskId)).toBe("needs_review")
  await page.reload()
  await page.getByText("Browser bounded analysis").first().click()
  await page.getByRole("tab", { name: "context" }).click()
  await expect(page.getByText("Immutable context bundle")).toBeVisible()
  await expect(
    page.getByText("project:project-evidence-loop", { exact: false }).first(),
  ).toBeVisible()
  await page.getByRole("tab", { name: "execution" }).click()
  await expect(page.getByText("deterministic backend completed", { exact: false })).toBeVisible()
  await expect(page.getByText("verification", { exact: true }).last()).toBeVisible()
  await page.getByLabel("I reviewed the task context and consequential action").check()
  await page.getByRole("button", { name: "Accept verified output" }).click()
  await expect.poll(() => taskState(page, taskId)).toBe("completed")

  const dependentResponse = await page.request.post(`/api/v1/projects/${projectId}/agents`, {
    data: {
      title: "Browser dependent writing",
      task_type: "writing",
      backend: "fake",
      dependency_ids: [taskId],
      expected_outputs: ["A reviewed writing proposal"],
    },
  })
  expect(dependentResponse.ok()).toBeTruthy()
  const dependentId = (await dependentResponse.json()).item.id as string

  await page.reload()
  await page.getByRole("button", { name: "DAG" }).click()
  await page.getByLabel("Focus DAG task").selectOption(dependentId)
  await expect(page.getByText(`${taskId} · completed`)).toBeVisible()
  await page.getByRole("button", { name: "History" }).click()
  await page.getByText("Browser bounded analysis").first().click()
  await page.getByLabel("Handoff target").selectOption(dependentId)
  await page
    .getByLabel("Handoff summary")
    .fill("The deterministic attempt passed verification and was accepted by the researcher.")
  await page.getByRole("button", { name: "Create handoff" }).click()
  await expect(page.getByText("Action recorded", { exact: false })).toBeVisible()

  const createCodingTask = async (title: string, content: string) => {
    const response = await page.request.post(`/api/v1/projects/${projectId}/agents`, {
      data: {
        title,
        task_type: "coding",
        backend: "fake",
        repository_scope: { relative_path: "repositories/browser-code", source_branch: "main" },
        approval_policy: { before_execution: false },
        verification_policy: { required_files: ["README.md"] },
        inputs: { fake_changes: { "README.md": content } },
      },
    })
    expect(response.ok()).toBeTruthy()
    const id = (await response.json()).item.id as string
    const started = await page.request.post(`/api/v1/projects/${projectId}/agents/${id}/start`, {
      data: { confirmed: true, asynchronous: false },
    })
    expect(started.ok()).toBeTruthy()
    return id
  }

  const acceptedPatchId = await createCodingTask(
    "Browser accepted coding patch",
    "# Browser fixture\n\nAccepted proposal.\n",
  )
  await page.goto("/agents")
  await page.getByText("Browser accepted coding patch").first().click()
  await page.getByRole("tab", { name: "patch" }).click()
  await expect(page.getByText("Accepted proposal.", { exact: false })).toBeVisible()
  await page.getByLabel("I reviewed the task context and consequential action").check()
  await page.getByRole("button", { name: "Accept patch" }).click()
  await expect.poll(() => taskState(page, acceptedPatchId)).toBe("completed")

  const rejectedPatchId = await createCodingTask(
    "Browser rejected coding patch",
    "# Browser fixture\n\nRejected proposal.\n",
  )
  await page.reload()
  await page.getByText("Browser rejected coding patch").first().click()
  await page.getByRole("tab", { name: "patch" }).click()
  await page.getByLabel("I reviewed the task context and consequential action").check()
  await page.getByRole("button", { name: "Reject", exact: true }).click()
  await expect.poll(() => taskState(page, rejectedPatchId)).toBe("cancelled")

  const writingResponse = await page.request.post(`/api/v1/projects/${projectId}/agents`, {
    data: {
      title: "Browser writing patch approval",
      task_type: "writing",
      backend: "fake",
      approval_policy: { before_execution: false },
      inputs: {
        fake_outputs: {
          writing_patch: {
            target_file: "projects/evidence-loop/paper/arxiv/main.md",
            action: "manual",
            proposed_text: "# Browser reviewed paper patch\n",
          },
        },
      },
    },
  })
  const writingId = (await writingResponse.json()).item.id as string
  expect(
    (
      await page.request.post(`/api/v1/projects/${projectId}/agents/${writingId}/start`, {
        data: { confirmed: true, asynchronous: false },
      })
    ).ok(),
  ).toBeTruthy()
  await page.goto("/agents")
  await page.getByRole("button", { name: /Approval inbox/ }).click()
  const writingApproval = page
    .locator(".approval-grid article")
    .filter({ hasText: "Browser writing patch approval" })
  await page.getByLabel("I reviewed the selected payload hashes").check()
  await writingApproval.getByRole("button", { name: "Approve" }).click()
  await expect.poll(() => taskState(page, writingId)).toBe("completed")

  const experimentResponse = await page.request.post(`/api/v1/projects/${projectId}/agents`, {
    data: {
      title: "Browser experiment approval",
      task_type: "experiment",
      backend: "fake",
      approval_policy: { before_execution: false },
      inputs: {
        fake_outputs: {
          experiment_proposal: {
            experiment_id: "experiment-evidence-loop-001",
            run_id: "run-browser-agent-approved",
            argv: ["python", "-c", "print('agent experiment approved')"],
            working_directory: ".",
            wait: true,
          },
        },
      },
    },
  })
  const experimentId = (await experimentResponse.json()).item.id as string
  expect(
    (
      await page.request.post(`/api/v1/projects/${projectId}/agents/${experimentId}/start`, {
        data: { confirmed: true, asynchronous: false },
      })
    ).ok(),
  ).toBeTruthy()
  await page.reload()
  await page.getByRole("button", { name: /Approval inbox/ }).click()
  const experimentApproval = page
    .locator(".approval-grid article")
    .filter({ hasText: "Browser experiment approval" })
  await page.getByLabel("I reviewed the selected payload hashes").check()
  await experimentApproval.getByRole("button", { name: "Approve" }).click()
  await expect
    .poll(async () => {
      const response = await page.request.get(
        `/api/v1/projects/${projectId}/agents/${experimentId}`,
      )
      return (await response.json()).item.outputs.run_id
    })
    .toBe("run-browser-agent-approved")

  const cancellableResponse = await page.request.post(`/api/v1/projects/${projectId}/agents`, {
    data: {
      title: "Browser cancellable attempt",
      task_type: "analysis",
      backend: "fake",
      approval_policy: { before_execution: false },
      budget: { max_attempts: 2, timeout_seconds: 30 },
      inputs: { fake_mode: "long_running", fake_seconds: 5 },
    },
  })
  expect(cancellableResponse.ok()).toBeTruthy()
  const cancellableId = (await cancellableResponse.json()).item.id as string
  await page.reload()
  await page.getByText("Browser cancellable attempt").first().click()
  await page.getByLabel("I reviewed the task context and consequential action").check()
  await page.getByRole("button", { name: "Run", exact: true }).click()
  await expect.poll(() => taskState(page, cancellableId)).toMatch(/running|waiting_for_agent/)
  await page.getByLabel("I reviewed the task context and consequential action").check()
  await page.getByRole("button", { name: "Cancel", exact: true }).click()
  await expect.poll(() => taskState(page, cancellableId)).toBe("cancelled")
  expect(
    (
      await page.request.patch(`/api/v1/projects/${projectId}/agents/${cancellableId}`, {
        data: { inputs: { fake_mode: "success" } },
      })
    ).ok(),
  ).toBeTruthy()
  await page.reload()
  await page.getByRole("button", { name: "History" }).click()
  await page.getByText("Browser cancellable attempt").first().click()
  await page.getByLabel("I reviewed the task context and consequential action").check()
  await page.getByRole("button", { name: "Retry" }).click()
  await expect.poll(() => taskState(page, cancellableId)).toBe("needs_review")

  await page.reload()
  await page.getByRole("button", { name: "History" }).click()
  await expect(page.getByText("Browser cancellable attempt").first()).toBeVisible()
  await expect(page.getByText("#2", { exact: true })).toBeVisible()
  await expectAccessible(page)
})
