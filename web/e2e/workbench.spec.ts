import { expect, test } from "@playwright/test"
import AxeBuilder from "@axe-core/playwright"
import { execFileSync } from "node:child_process"

const root = "/tmp/researchinfra-playwright"
const workspace = `${root}/workspace`

async function expectAccessible(page: import("@playwright/test").Page) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
  expect(results.violations.filter((item) => ["serious", "critical"].includes(item.impact ?? ""))).toEqual([])
}

function markBatchInterrupted(batchId: string) {
  const script = [
    "import sys, yaml",
    "from pathlib import Path",
    "path = Path(sys.argv[1]) / 'imports' / 'batches' / f'{sys.argv[2]}.yaml'",
    "data = yaml.safe_load(path.read_text(encoding='utf-8'))",
    "data['status'] = 'processing'",
    "data['items'][0]['status'] = 'registered'",
    "data['items'][0]['operation'] = 'Simulated interrupted registration'",
    "data['items'][0]['retryable'] = False",
    "path.write_text(yaml.safe_dump(data, sort_keys=False), encoding='utf-8')",
  ].join("; ")
  const executable = process.env.CI ? "python" : "conda"
  const args = process.env.CI
    ? ["-c", script, workspace, batchId]
    : ["run", "-n", "researchinfra", "python", "-c", script, workspace, batchId]
  execFileSync(executable, args)
}

test.describe.serial("first-run research workflow", () => {
  test("launcher creates, switches, and reopens a workspace", async ({ page }) => {
    const switched = await page.request.post("/api/v1/launcher/switch")
    expect(switched.ok()).toBeTruthy()
    await page.goto("/")
    await expect(page.getByRole("heading", { name: "Open your research workspace" })).toBeVisible()
    await expectAccessible(page)
    await page.getByRole("tab", { name: "Create new" }).click()
    await page.getByLabel("Workspace path").fill(workspace)
    await page.getByLabel("Display name optional").fill("Browser Research Lab")
    await page.getByRole("button", { name: "Create workspace" }).click()
    await expect(page.getByRole("heading", { name: "Workbench" })).toBeVisible()
    await expect(page.getByRole("heading", { name: "A clean, inspectable workspace" })).toBeVisible()
    await expectAccessible(page)
    await page.getByRole("button", { name: "Switch workspace" }).click()
    await expect(page.getByRole("heading", { name: "Open your research workspace" })).toBeVisible()
    await page.getByRole("button", { name: /^Browser Research Lab/ }).click()
    await expect(page.getByRole("heading", { name: "Workbench" })).toBeVisible()
  })

  test("imports a PDF, extracts text, and saves exact evidence", async ({ page }) => {
    await page.goto("/import")
    await page.getByLabel("Choose import files").setInputFiles(`${root}/browser-paper.pdf`)
    await expect(page.getByText("Browser Imported Paper").first()).toBeVisible()
    await expect(page.getByText("Managed file", { exact: true })).toBeVisible()
    await expectAccessible(page)
    await page.getByRole("button", { name: /Import 1 selected/ }).click()
    await expect(page.getByRole("heading", { name: "1 source imported" })).toBeVisible()
    await page.getByRole("link", { name: "Inspect extracted text" }).click()
    const text = page.getByText("ResearchInfra exact browser evidence text for grounded claims.", { exact: false })
    await expect(text).toBeVisible()
    await text.evaluate((node) => {
      const selection = window.getSelection()
      const range = document.createRange()
      range.selectNodeContents(node)
      selection?.removeAllRanges()
      selection?.addRange(range)
      node.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }))
    })
    await expect(page.getByText("Save selected evidence")).toBeVisible()
    await page.getByRole("button", { name: "Save evidence" }).click()
    await page.getByRole("button", { name: "Evidence", exact: true }).click()
    await expect(page.getByText("ResearchInfra exact browser evidence text", { exact: false })).toBeVisible()
  })

  test("imports bibliography, edits metadata, and resolves a hash duplicate", async ({ page }) => {
    await page.goto("/import")
    await page.getByRole("button", { name: "Bibliography Paste BibTeX or RIS, or upload an export" }).click()
    await page.getByLabel("Bibliography content").fill(`
@article{one, title={First Browser Record}, author={Ada Lovelace}, year={2025}, doi={10.1000/browser-one}}
@inproceedings{two, title={Uncorrected Browser Record}, author={Grace Hopper}, year={2024}, booktitle={Local Systems}}
`)
    await page.getByRole("button", { name: /Analyze bibliography/ }).click()
    await expect(page.getByText("2 candidates")).toBeVisible()
    await page.getByText("Uncorrected Browser Record").first().click()
    await page.getByLabel("Title").fill("Corrected Browser Record")
    await page.getByLabel("Title").press("Tab")
    await expect.poll(async () => (await page.request.get("/api/v1/imports/batches")).json()).toEqual(expect.objectContaining({ total: expect.any(Number) }))
    await page.getByRole("button", { name: /Import 2 selected/ }).click()
    await expect(page.getByRole("heading", { name: "2 sources imported" })).toBeVisible()
    await page.goto("/library?type=sources")
    await expect(page.getByText("Corrected Browser Record")).toBeVisible()

    await page.goto("/import")
    await page.getByLabel("Choose import files").setInputFiles(`${root}/same-content-renamed.pdf`)
    await expect(page.getByText("Identical SHA-256 file content")).toBeVisible()
    await expect(page.getByLabel("Duplicate decision")).toHaveValue("skip")
    await page.getByRole("button", { name: /Import 1 selected/ }).click()
    await expect(page.getByText("Skipped duplicate", { exact: false })).toBeVisible()
    const sources = await page.request.get("/api/v1/sources")
    expect((await sources.json()).total).toBe(3)

    const batches = await (await page.request.get("/api/v1/imports/batches")).json()
    const duplicateBatchId = batches.items[0].id as string
    markBatchInterrupted(duplicateBatchId)
    await page.getByRole("button", { name: "Switch workspace" }).click()
    await page.getByRole("button", { name: /^Browser Research Lab/ }).click()
    await expect(page.getByRole("heading", { name: "Workbench" })).toBeVisible()
    await page.goto("/import")
    await expect(page.getByText("interrupted", { exact: true }).first()).toBeVisible()
    await page.getByRole("button", { name: /1 uploaded file.*interrupted/i }).first().click()
    await page.getByRole("button", { name: "Retry", exact: true }).click()
    await expect(page.getByText("Import completed", { exact: true })).toBeVisible()
  })

  test("surfaces bounded failure and security states without internal errors", async ({ page }) => {
    await page.goto("/import")
    await page.getByRole("button", { name: "Bibliography Paste BibTeX or RIS, or upload an export" }).click()
    await page.getByLabel("Bibliography content").fill("@article{broken, title={Missing close}")
    await page.getByRole("button", { name: /Analyze bibliography/ }).click()
    await expect(page.getByRole("alert")).toContainText("Malformed BibTeX")
    await expect(page.getByRole("alert")).not.toContainText("Traceback")

    await page.getByRole("button", { name: "Existing URL Bounded HTTP or HTTPS import" }).click()
    await page.getByLabel("HTTP or HTTPS URL").fill("file:///etc/passwd")
    await page.getByRole("button", { name: /Analyze url/ }).click()
    await expect(page.getByRole("alert")).toContainText("HTTP and HTTPS")

    await page.getByLabel("HTTP or HTTPS URL").fill("http://127.0.0.1:1/unreachable")
    await page.getByRole("button", { name: /Analyze url/ }).click()
    await expect(page.getByRole("alert")).toContainText("Remote request failed")

    await page.getByRole("button", { name: "Files & folders PDF, Markdown, text, HTML, BibTeX, RIS or JSON" }).click()
    await page.getByLabel("Choose import folder").setInputFiles(`${root}/folder-import`)
    await expect(page.getByText("folder note", { exact: true }).first()).toBeVisible()
    await page.getByRole("button", { name: "New import" }).click()

    await page.getByLabel("Choose import files").setInputFiles({
      name: "../../malicious.html",
      mimeType: "application/octet-stream",
      buffer: Buffer.from("<html><title>Traversal-safe HTML</title><body>safe content</body></html>"),
    })
    await expect(page.getByText("malicious.html").first()).toBeVisible()
    await expect(page.getByText("../../malicious.html")).toHaveCount(0)
    await page.getByRole("button", { name: "New import" }).click()

    await page.getByLabel("Choose import files").setInputFiles(`${root}/oversized.txt`)
    await expect(page.getByRole("alert")).toContainText("100 MiB file limit")

    await page.getByRole("button", { name: "Switch workspace" }).click()
    await page.getByLabel("Workspace path").fill(`${root}/not-a-workspace`)
    await page.getByRole("button", { name: "Open workspace" }).click()
    await expect(page.getByRole("alert")).toContainText("Workspace config not found")
  })
})
