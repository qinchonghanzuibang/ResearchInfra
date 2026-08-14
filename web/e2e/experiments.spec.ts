import AxeBuilder from "@axe-core/playwright"
import { expect, test } from "@playwright/test"

const projectId = "project-evidence-loop"

test("reproducible experiment workbench uses real canonical fixture data", async ({ page }) => {
  await page.request.post("/api/v1/launcher/switch")
  await page.goto("/")
  await page.getByLabel("Workspace path").fill("/tmp/researchinfra-playwright/visual-workspace")
  await page.getByRole("button", { name: "Open workspace" }).click()
  await expect(page.getByRole("heading", { name: "Workbench" })).toBeVisible()
  await page.goto(`/projects/${projectId}?tab=experiments`)

  await expect(page.getByText("Remote A100 seed 1")).toBeVisible()
  await page.getByText("Remote A100 seed 1").click()
  await expect(page.getByText("Local / remote commit mismatch")).toBeVisible()
  await expect(page.getByText("NVIDIA A100 80GB", { exact: true })).toBeVisible()
  await expect(page.getByRole("button", { name: "Refresh artifacts" })).toBeVisible()

  await page.getByRole("button", { name: "launch" }).click()
  await expect(page.getByLabel("Remote profile")).toContainText("Visual GPU cluster")
  const submit = page.getByRole("button", { name: "Submit remote run" })
  await expect(submit).toBeDisabled()
  await page.getByLabel("Remote profile").selectOption("visual-gpu")
  await page.getByRole("checkbox", { name: /I reviewed the argv/ }).check()
  await expect(submit).toBeEnabled()

  await page.getByRole("button", { name: "coverage" }).click()
  await expect(page.getByText("baseline-missing")).toBeVisible()
  await expect(page.getByText("ablation-missing")).toBeVisible()
  await page.getByRole("button", { name: "analysis" }).click()
  await expect(page.getByText("Visual accuracy analysis")).toBeVisible()

  await page.getByRole("tab", { name: "results" }).click()
  await expect(page.getByRole("alert").getByText("Evidence changed — verification required.")).toBeVisible()
  await expect(page.getByText("Visual accuracy table")).toBeVisible()
  await expect(page.getByText("Cell provenance").first()).toBeVisible()

  const accessibility = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
  expect(accessibility.violations.filter((item) => ["serious", "critical"].includes(item.impact ?? ""))).toEqual([])
})
