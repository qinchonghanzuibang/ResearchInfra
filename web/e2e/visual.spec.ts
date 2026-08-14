import AxeBuilder from "@axe-core/playwright"
import { expect, test } from "@playwright/test"

const root = "/tmp/researchinfra-playwright"
const projectId = "project-evidence-loop"

async function captureMatrix(
  page: import("@playwright/test").Page,
  testInfo: import("@playwright/test").TestInfo,
  label: string,
) {
  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1280, height: 800 },
    { width: 1024, height: 768 },
  ]) {
    await page.setViewportSize(viewport)
    await page.evaluate(() => window.scrollTo(0, 0))
    for (const theme of ["light", "dark"] as const) {
      await page.evaluate((value) => {
        document.documentElement.dataset.theme = value
      }, theme)
      await page.screenshot({
        path: testInfo.outputPath(`${label}-${viewport.width}x${viewport.height}-${theme}.png`),
        animations: "disabled",
        fullPage: true,
      })
    }
  }
}

async function expectAccessible(page: import("@playwright/test").Page) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
  expect(
    results.violations.filter((item) => ["serious", "critical"].includes(item.impact ?? "")),
  ).toEqual([])
}

test("changed semantic surfaces visual and accessibility matrix", async ({ page }, testInfo) => {
  test.setTimeout(180_000)
  await page.request.post("/api/v1/launcher/switch")
  await page.goto("/")
  await page.getByLabel("Workspace path").fill(`${root}/visual-workspace`)
  await page.getByRole("button", { name: "Open workspace" }).click()
  await expect(page.getByRole("heading", { name: "Workbench" })).toBeVisible()
  expect((await page.request.post("/api/v1/semantic/rebuild")).ok()).toBeTruthy()

  await page.goto(`/search?q=evidence&mode=hybrid&project_id=${projectId}`)
  await expect(page.getByText(/requested hybrid · effective hybrid/)).toBeVisible()
  await captureMatrix(page, testInfo, "semantic-search")
  await expectAccessible(page)

  await page.goto("/assistant")
  await page.getByLabel("Project scope").selectOption(projectId)
  await page.getByLabel("Question").fill("Why preserve evidence links?")
  await page.getByRole("button", { name: "Ask with evidence" }).click()
  await expect(page.getByText("The retrieved workspace evidence directly addresses the question.")).toBeVisible()
  await captureMatrix(page, testInfo, "research-assistant")
  await expectAccessible(page)

  const claimResponse = await page.request.post(`/api/v1/projects/${projectId}/claims`, {
    data: { text: "Research infrastructure should preserve evidence links." },
  })
  expect(claimResponse.ok()).toBeTruthy()
  expect((await page.request.post("/api/v1/semantic/rebuild")).ok()).toBeTruthy()
  await page.goto(`/projects/${projectId}?tab=claims`)
  await page.getByText("Research infrastructure should preserve evidence links.").first().click()
  await page.getByRole("button", { name: "Find evidence" }).click()
  await expect(page.getByText("Ranked suggestions · human review required")).toBeVisible()
  await captureMatrix(page, testInfo, "claim-evidence-suggestions")
  await expectAccessible(page)

  await page.goto(`/projects/${projectId}?tab=paper`)
  await expect(page.getByText("Evidence-constrained workspace")).toBeVisible()
  await captureMatrix(page, testInfo, "paper-workspace")
  await expectAccessible(page)
  await page.getByRole("button", { name: "citations" }).click()
  await captureMatrix(page, testInfo, "paper-citation-picker")
  await expectAccessible(page)
  await page.getByRole("button", { name: "assets" }).click()
  await captureMatrix(page, testInfo, "paper-assets")
  await expectAccessible(page)
  await page.getByRole("button", { name: "Run all checks" }).click()
  await page.getByRole("button", { name: "checks", exact: true }).click()
  await captureMatrix(page, testInfo, "paper-checks")
  await expectAccessible(page)

  await page.getByRole("tab", { name: "reviews" }).click()
  await page.getByPlaceholder("Paste manually exported reviewer feedback…").fill("- Clarify the visual fixture limitation.")
  await page.getByRole("button", { name: "Preview concerns" }).click()
  await captureMatrix(page, testInfo, "paper-reviews-rebuttal")
  await expectAccessible(page)

  await page.getByRole("tab", { name: "submission" }).click()
  await captureMatrix(page, testInfo, "paper-submission")
  await expectAccessible(page)

  await page.goto("/library?type=documents")
  const comparisonChecks = page.getByRole("checkbox", { name: /for comparison/ })
  await expect(comparisonChecks).toHaveCount(2)
  await comparisonChecks.nth(0).check()
  await comparisonChecks.nth(1).check()
  await page.getByRole("button", { name: "Compare 2" }).click()
  await expect(page.getByRole("heading", { name: "Literature comparison" })).toBeVisible()
  await captureMatrix(page, testInfo, "literature-comparison")
  await expectAccessible(page)

  await page.goto("/settings")
  await expect(page.getByRole("heading", { name: "Semantic evidence index" })).toBeVisible()
  await captureMatrix(page, testInfo, "platform-settings")
  await expectAccessible(page)

  await page.goto(`/projects/${projectId}?tab=experiments`)
  await expect(page.getByText("Remote A100 seed 1")).toBeVisible()
  await page.getByText("Remote A100 seed 1").click()
  await captureMatrix(page, testInfo, "experiment-runs-inspector")
  await expectAccessible(page)
  for (const mode of ["overview", "launch", "compare", "coverage", "analysis"]) {
    await page.getByRole("button", { name: mode }).click()
    await captureMatrix(page, testInfo, `experiment-${mode}`)
    await expectAccessible(page)
  }
  await page.getByRole("tab", { name: "results" }).click()
  await expect(page.getByRole("alert").getByText("Evidence changed — verification required.")).toBeVisible()
  await captureMatrix(page, testInfo, "experiment-results-stale")
  await expectAccessible(page)

  await page.goto("/agents")
  await expect(page.getByRole("heading", { name: "Agent Workspace" })).toBeVisible()
  await expect(page.getByText("Analyze verified visual runs").first()).toBeVisible()
  await captureMatrix(page, testInfo, "agents-queue-inspector")
  await expectAccessible(page)
  await page.getByRole("button", { name: "DAG" }).click()
  await expect(page.getByRole("heading", { name: "Task dependency graph" })).toBeVisible()
  await captureMatrix(page, testInfo, "agents-dag")
  await expectAccessible(page)
  await page.getByRole("button", { name: /Approval inbox/ }).click()
  await expect(page.getByRole("heading", { name: "Approval inbox" })).toBeVisible()
  await captureMatrix(page, testInfo, "agents-approval-inbox")
  await expectAccessible(page)
  await page.getByRole("button", { name: "History" }).click()
  await expect(page.getByRole("heading", { name: "Task and attempt history" })).toBeVisible()
  await captureMatrix(page, testInfo, "agents-history")
  await expectAccessible(page)

  await page.request.post("/api/v1/launcher/switch")
  await page.goto("/")
  await page.getByLabel("Workspace path").fill(`${root}/large-workspace`)
  await page.getByRole("button", { name: "Open workspace" }).click()
  await expect(page.getByRole("button", { name: "Switch workspace" })).toBeVisible()

  await page.goto("/library?type=sources")
  await expect(page.getByRole("button", { name: /Load 100 more/ })).toBeVisible()
  await captureMatrix(page, testInfo, "large-library")
  await expectAccessible(page)

  await page.goto("/search?q=synthetic&mode=keyword")
  await expect(page.getByText(/Synthetic benchmark/).first()).toBeVisible()
  await captureMatrix(page, testInfo, "large-search")
  await expectAccessible(page)

  await page.goto("/agents")
  await expect(page.getByRole("button", { name: /Load 100 more/ })).toBeVisible()
  await captureMatrix(page, testInfo, "large-agents")
  await expectAccessible(page)
})
