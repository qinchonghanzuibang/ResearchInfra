import AxeBuilder from "@axe-core/playwright"
import { expect, test } from "@playwright/test"

const root = "/tmp/researchinfra-playwright"
const projectId = "project-evidence-loop"

async function openVisualWorkspace(page: import("@playwright/test").Page) {
  await page.request.post("/api/v1/launcher/switch")
  await page.goto("/")
  await page.getByLabel("Workspace path").fill(`${root}/visual-workspace`)
  await page.getByRole("button", { name: "Open workspace" }).click()
  await expect(page.getByRole("heading", { name: "Workbench" })).toBeVisible()
}

async function expectAccessible(page: import("@playwright/test").Page) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
  expect(
    results.violations.filter((item) => ["serious", "critical"].includes(item.impact ?? "")),
  ).toEqual([])
}

test.describe.serial("evidence-constrained paper lifecycle", () => {
  test("edits paper, inserts provenance, checks stale state, reviews, snapshots, and packages", async ({ page }) => {
    test.setTimeout(120_000)
    await openVisualWorkspace(page)

    const claim = await page.request.post(`/api/v1/projects/${projectId}/claims`, {
      data: { text: "Unsupported browser fixture claim requiring evidence." },
    })
    expect(claim.ok()).toBeTruthy()
    const claimId = (await claim.json()).item.id as string
    expect((await page.request.patch(`/api/v1/projects/${projectId}/paper`, {
      data: { claims: [claimId] },
    })).ok()).toBeTruthy()

    await page.goto(`/projects/${projectId}?tab=paper`)
    await expect(page.getByText("Evidence-constrained workspace")).toBeVisible()
    await expect(page.getByRole("button", { name: "Introduction" }).first()).toBeVisible()
    const editor = page.getByRole("textbox", { name: "Draft editor" })
    await editor.fill("# Browser Paper\n\n## Introduction\n\nReviewed browser fixture prose.\n")
    await page.getByRole("button", { name: "Save" }).click()
    await expect(page.getByText("Saved", { exact: true })).toBeVisible()

    await page.getByRole("button", { name: "citations" }).click()
    await page.getByLabel("Registered citation").selectOption("DemoSource2026")
    await page.getByRole("button", { name: "Insert at document end" }).click()
    await expect.poll(async () => (await page.request.get(`/api/v1/projects/${projectId}/paper`)).json()).toEqual(
      expect.objectContaining({ item: expect.objectContaining({ citations: expect.arrayContaining([expect.objectContaining({ key: "DemoSource2026", occurrences: expect.any(Array) })]) }) }),
    )

    await page.getByRole("button", { name: "assets" }).click()
    await expect(page.getByText("stale", { exact: true }).first()).toBeVisible()
    expect((await page.request.post(`/api/v1/projects/${projectId}/analyses/analysis-visual-accuracy/regenerate`)).ok()).toBeTruthy()
    expect((await page.request.post(`/api/v1/projects/${projectId}/results/tables`, { data: { analysis_id: "analysis-visual-accuracy", table_id: "table-visual-accuracy", title: "Visual accuracy table" } })).ok()).toBeTruthy()
    expect((await page.request.post(`/api/v1/projects/${projectId}/results/figures`, { data: { analysis_id: "analysis-visual-accuracy", figure_id: "figure-visual-refreshed", title: "Visual refreshed figure", plot_type: "errorbar" } })).ok()).toBeTruthy()
    await page.reload()
    await page.getByRole("button", { name: "assets" }).click()
    await page.getByLabel("Artifact").selectOption("table-visual-accuracy")
    await page.getByRole("button", { name: "Insert with provenance" }).click()
    await page.getByLabel("Kind").selectOption("figure")
    await page.getByLabel("Artifact").selectOption("figure-visual-refreshed")
    await page.getByRole("button", { name: "Insert with provenance" }).click()

    await page.getByRole("button", { name: "Run all checks" }).click()
    await page.getByRole("button", { name: "checks", exact: true }).click()
    await expect(page.getByText(/Claim evidence status is missing/).first()).toBeVisible()
    await expectAccessible(page)

    await page.getByRole("tab", { name: "submission" }).click()
    await page.getByLabel("Next phase").selectOption("anonymous_submission")
    await page.getByRole("checkbox", { name: "I reviewed identity metadata, checks, and the requested phase" }).check()
    await page.getByRole("button", { name: "Confirm phase transition" }).click()
    await expect(page.locator(".phase-banner strong")).toHaveText("anonymous_submission")
    await page.getByRole("checkbox", { name: "I explicitly confirm this submission boundary" }).check()
    await page.getByRole("button", { name: "Create snapshot" }).click()
    await expect(page.getByText(/Snapshot snapshot-anonymous_submission/)).toBeVisible()

    await page.getByRole("tab", { name: "reviews" }).click()
    await page.getByPlaceholder("Paste manually exported reviewer feedback…").fill("- Link the result to the browser experiment.\n- Clarify the paper limitation.")
    await page.getByRole("button", { name: "Preview concerns" }).click()
    await expect(page.locator(".review-candidate textarea").first()).toHaveValue("Link the result to the browser experiment.")
    await page.getByRole("button", { name: "Import accepted concerns" }).click()
    await expect(page.getByText("Link the result to the browser experiment.").first()).toBeVisible()
    await page.getByText("Link the result to the browser experiment.").first().click()
    await page.getByLabel("Experiment IDs").fill("experiment-evidence-loop-001")
    await page.getByLabel("Status").selectOption("resolved")
    await page.getByLabel("Grounded response").fill("The existing fixture experiment is linked; scientific interpretation still requires review.")
    await page.getByRole("button", { name: "Save concern" }).click()
    await expectAccessible(page)

    await page.getByRole("tab", { name: "submission" }).click()
    await page.getByLabel("Reviewed author name").fill("Browser Fixture Author")
    await page.getByRole("button", { name: "Save author metadata" }).click()
    await page.getByLabel("Next phase").selectOption("camera_ready")
    await page.getByRole("checkbox", { name: "I reviewed identity metadata, checks, and the requested phase" }).check()
    await page.getByRole("button", { name: "Confirm phase transition" }).click()
    await expect(page.locator(".phase-banner strong")).toHaveText("camera_ready")
    await page.locator(".panel").filter({ hasText: "Snapshot and package" }).locator("select").selectOption("camera_ready")
    await page.getByRole("checkbox", { name: "I explicitly confirm this submission boundary" }).check()
    await page.getByRole("button", { name: "Create package" }).click()
    await expect(page.getByText(/Package projects\/evidence-loop\/submissions/)).toBeVisible()
    await expectAccessible(page)
  })
})
