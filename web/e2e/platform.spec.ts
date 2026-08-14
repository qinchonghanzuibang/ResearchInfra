import AxeBuilder from "@axe-core/playwright"
import { expect, test } from "@playwright/test"

const root = "/tmp/researchinfra-playwright"

async function openWorkspace(page: import("@playwright/test").Page, path: string) {
  await page.request.post("/api/v1/launcher/switch")
  await page.goto("/")
  await page.getByLabel("Workspace path").fill(path)
  await page.getByRole("button", { name: "Open workspace" }).click()
  await expect(page.getByRole("button", { name: "Switch workspace" })).toBeVisible()
}

async function expectAccessible(page: import("@playwright/test").Page) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
  expect(
    results.violations.filter((item) => ["serious", "critical"].includes(item.impact ?? "")),
  ).toEqual([])
}

test("extension manager and explicit workspace lifecycle", async ({ page }) => {
  test.setTimeout(120_000)
  await openWorkspace(page, `${root}/platform-workspace`)
  await page.goto("/settings")

  const importer = page.getByTestId("plugin-list").locator(".plugin-row").filter({ hasText: "reference-importer" })
  await expect(importer).toBeVisible()
  const enable = importer.getByRole("button", { name: "Enable" })
  if (await enable.isVisible()) await enable.click()
  await importer.getByRole("button", { name: "Test" }).click()
  await expect(page.getByText("Deterministic reference is ready.")).toBeVisible()
  await importer.getByText("Configuration & diagnostics").click()
  await importer.getByLabel("Reference Importer workspace configuration").fill('{"mode":"preview"}')
  await importer.getByRole("button", { name: "Save configuration" }).click()
  await expect(page.getByText("Plugin configuration saved without credential values.")).toBeVisible()

  await page.getByRole("button", { name: "Run doctor" }).click()
  await expect(page.getByTestId("doctor-findings")).toBeVisible()
  await expect(page.getByText("0.1 → 0.2")).toBeVisible()
  await page.getByRole("button", { name: "Back up and migrate" }).click()
  await expect(page.getByText("Migration report saved and hashes verified.")).toBeVisible()

  const archive = `${root}/platform-backup.zip`
  const restored = `${root}/platform-restored`
  await page.getByLabel("Backup archive path").fill(archive)
  await page.getByRole("button", { name: "Create verified backup" }).click()
  await expect(page.getByText(/files archived and hashed/)).toBeVisible()
  await page.getByLabel("Restore archive").fill(archive)
  await page.getByLabel("Restore destination").fill(restored)
  await page.getByRole("button", { name: "Preview conflicts" }).click()
  await expect(page.getByText(/0 conflicts/)).toBeVisible()
  await page.getByRole("button", { name: "Restore verified backup" }).click()
  await expect(page.getByText("Restore complete and manifest verified.")).toBeVisible()
  await expectAccessible(page)
})

test("large workspace lists stay bounded and progressively reveal records", async ({ page }) => {
  test.setTimeout(120_000)
  await openWorkspace(page, `${root}/large-workspace`)

  await page.goto("/library?type=sources")
  await expect(page.getByRole("button", { name: /Load 100 more/ })).toBeVisible()
  await expect(page.getByTestId("paginated-library").locator(".object-row")).toHaveCount(100)
  await page.getByRole("button", { name: /Load 100 more/ }).click()
  await expect(page.getByTestId("paginated-library").locator(".object-row")).toHaveCount(200)

  await page.goto("/search?q=synthetic&mode=keyword")
  await expect(page.getByText(/Synthetic benchmark/).first()).toBeVisible()

  await page.goto("/projects/project-bench-000?tab=experiments")
  await page.getByRole("button", { name: "runs", exact: true }).click()
  await expect(page.getByRole("button", { name: /Load 200 more runs/ })).toBeVisible()
  await page.getByRole("button", { name: /Load 200 more runs/ }).click()
  await expect(page.locator("tbody tr")).toHaveCount(250)

  await page.getByRole("tab", { name: "claims" }).click()
  await expect(page.getByRole("button", { name: /Load 100 more claims/ })).toBeVisible()
  await page.getByRole("button", { name: /Load 100 more claims/ }).click()
  await expect(page.getByTestId("paginated-claims").locator(".claim-row")).toHaveCount(200)

  await page.goto("/agents")
  await expect(page.getByRole("button", { name: /Load 100 more/ })).toBeVisible()
  await page.getByRole("button", { name: /Load 100 more/ }).click()
  await expect(page.getByTestId("paginated-agent-queue").locator(".agent-queue-row")).toHaveCount(200)
  await expectAccessible(page)
})
