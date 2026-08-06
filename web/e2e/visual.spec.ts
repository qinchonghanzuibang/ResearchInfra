import { expect, test } from "@playwright/test"
import AxeBuilder from "@axe-core/playwright"

const root = "/tmp/researchinfra-playwright"

async function captureMatrix(page: import("@playwright/test").Page, testInfo: import("@playwright/test").TestInfo, label: string) {
  for (const viewport of [{ width: 1440, height: 900 }, { width: 1280, height: 800 }, { width: 1024, height: 768 }]) {
    await page.setViewportSize(viewport)
    await page.evaluate(() => window.scrollTo(0, 0))
    for (const theme of ["light", "dark"] as const) {
      await page.evaluate((value) => { document.documentElement.dataset.theme = value }, theme)
      await page.screenshot({ path: testInfo.outputPath(`${label}-${viewport.width}x${viewport.height}-${theme}.png`), animations: "disabled" })
    }
  }
}

async function expectAccessible(page: import("@playwright/test").Page) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
  expect(results.violations.filter((item) => ["serious", "critical"].includes(item.impact ?? ""))).toEqual([])
}

test("visual and accessibility matrix for primary research views", async ({ page }, testInfo) => {
  await page.goto("/")
  await expect(page.getByRole("heading", { name: "Open your research workspace" })).toBeVisible()
  await captureMatrix(page, testInfo, "launcher")

  await page.getByRole("tab", { name: "Create new" }).click()
  await page.getByLabel("Workspace path").fill(`${root}/visual-empty`)
  await page.getByLabel("Display name optional").fill("Visual QA Lab")
  await page.getByRole("button", { name: "Create workspace" }).click()
  await expect(page.getByRole("heading", { name: "A clean, inspectable workspace" })).toBeVisible()
  await captureMatrix(page, testInfo, "empty-onboarding")

  await page.goto("/import")
  await expect(page.getByRole("heading", { name: "Import Hub" })).toBeVisible()
  await captureMatrix(page, testInfo, "import-select")
  await page.getByLabel("Choose import files").setInputFiles(`${root}/browser-paper.pdf`)
  await expect(page.getByText("Browser Imported Paper").first()).toBeVisible()
  await captureMatrix(page, testInfo, "import-preview")
  await page.getByRole("button", { name: /Import 1 selected/ }).click()
  await expect(page.getByRole("heading", { name: "1 source imported" })).toBeVisible()
  await page.getByRole("link", { name: "Inspect extracted text" }).click()
  await expect(page.getByText("ResearchInfra exact browser evidence text", { exact: false })).toBeVisible()
  await captureMatrix(page, testInfo, "library-document")
  await expectAccessible(page)

  await page.goto("/import")
  await page.getByLabel("Choose import files").setInputFiles(`${root}/same-content-renamed.pdf`)
  await expect(page.getByText("Identical SHA-256 file content")).toBeVisible()
  await captureMatrix(page, testInfo, "import-preview-duplicate")
  const batchResponse = await page.request.get("/api/v1/imports/batches")
  const currentBatch = (await batchResponse.json()).items[0]
  const processing = {
    ...currentBatch,
    status: "processing",
    items: currentBatch.items.map((item: Record<string, unknown>) => ({ ...item, status: "extracting", operation: "Extracting text" })),
  }
  await page.route(`**/api/v1/imports/batches/${currentBatch.id}/commit`, (route) => route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify({ item: processing }) }))
  await page.route(`**/api/v1/imports/batches/${currentBatch.id}`, (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ item: processing }) }))
  await page.getByRole("button", { name: /Import 1 selected/ }).click()
  await expect(page.getByRole("heading", { name: "0 of 1 candidates resolved" })).toBeVisible()
  await captureMatrix(page, testInfo, "import-progress")
  await page.unrouteAll()

  await page.getByRole("button", { name: "Switch workspace" }).click()
  await page.getByLabel("Workspace path").fill(`${root}/visual-workspace`)
  await page.getByRole("button", { name: "Open workspace" }).click()
  await expect(page.getByRole("heading", { name: "Workbench" })).toBeVisible()
  await page.goto("/projects/project-evidence-loop?tab=claims")
  await expect(page.getByRole("heading", { name: "Claims", exact: true })).toBeVisible()
  await captureMatrix(page, testInfo, "claim-evidence-workbench")
  await page.goto("/graph")
  await expect(page.getByRole("heading", { name: "Evidence Graph" })).toBeVisible()
  await page.waitForTimeout(500)
  await captureMatrix(page, testInfo, "evidence-graph")
  await page.goto("/settings")
  await expect(page.getByRole("heading", { name: "Settings & diagnostics" })).toBeVisible()
  await captureMatrix(page, testInfo, "settings")
  await expectAccessible(page)

  await page.keyboard.press("Control+k")
  await expect(page.getByRole("dialog")).toBeVisible()
  await expectAccessible(page)
})
