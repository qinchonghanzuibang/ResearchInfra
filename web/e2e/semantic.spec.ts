import { execFileSync } from "node:child_process"

import AxeBuilder from "@axe-core/playwright"
import { expect, test } from "@playwright/test"

const root = "/tmp/researchinfra-playwright"
const workspace = `${root}/semantic-workspace`
const projectId = "project-semantic-evidence-study"

async function expectAccessible(page: import("@playwright/test").Page) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
  expect(
    results.violations.filter((item) => ["serious", "critical"].includes(item.impact ?? "")),
  ).toEqual([])
}

function writeProjectDraft() {
  const script = [
    "import sys",
    "from pathlib import Path",
    "path = Path(sys.argv[1]) / 'projects' / 'semantic-evidence-study' / 'paper' / 'arxiv' / 'main.md'",
    "path.write_text('Evidence links improve auditability by 12%. No benchmark result is reported. A human must verify both statements.', encoding='utf-8')",
  ].join("; ")
  if (process.env.CI) execFileSync("python", ["-c", script, workspace])
  else execFileSync("conda", ["run", "-n", "researchinfra", "python", "-c", script, workspace])
}

test("semantic retrieval, grounding, claim review, extraction, and comparison", async ({ page }) => {
  await page.request.post("/api/v1/launcher/switch")
  await page.goto("/")
  await page.getByRole("tab", { name: "Create new" }).click()
  await page.getByLabel("Workspace path").fill(workspace)
  await page.getByLabel("Display name optional").fill("Semantic Evidence Lab")
  await page.getByRole("button", { name: "Create workspace" }).click()
  await expect(page.getByRole("heading", { name: "Workbench" })).toBeVisible()

  await page.goto("/import")
  await page.getByLabel("Choose import files").setInputFiles([
    `${root}/browser-paper.pdf`,
    `${root}/comparison-paper.pdf`,
  ])
  await expect(page.getByText("Browser Imported Paper").first()).toBeVisible()
  await expect(page.getByText("Comparison Browser Paper").first()).toBeVisible()
  await page.getByRole("button", { name: /Import 2 selected/ }).click()
  await expect(page.getByRole("heading", { name: "2 sources imported" })).toBeVisible()
  await page.getByRole("link", { name: "Inspect extracted text" }).first().click()
  const evidenceText = page.getByText(
    "ResearchInfra exact browser evidence text for grounded claims.",
    { exact: false },
  )
  await expect(evidenceText).toBeVisible()
  await evidenceText.evaluate((node) => {
    const selection = window.getSelection()
    const range = document.createRange()
    range.selectNodeContents(node)
    selection?.removeAllRanges()
    selection?.addRange(range)
    node.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }))
  })
  await page.getByRole("button", { name: "Save evidence" }).click()

  await page.goto("/projects")
  await page.getByRole("button", { name: "New project" }).click()
  await page.getByLabel("Project title").fill("Semantic Evidence Study")
  await page.getByRole("button", { name: "Create project", exact: true }).click()
  await expect(page.getByText("Semantic Evidence Study").first()).toBeVisible()
  const initializedPaper = await page.request.post(`/api/v1/projects/${projectId}/paper/init`, {
    data: { venue: "arxiv" },
  })
  expect(initializedPaper.ok()).toBeTruthy()
  writeProjectDraft()

  const evidence = (await (await page.request.get("/api/v1/evidence")).json()).items[0]
  const projectEvidence = await page.request.post("/api/v1/evidence", {
    data: {
      source_id: evidence.source_id,
      document_id: evidence.document_id,
      quote: evidence.quote,
      section: evidence.section,
      chunk_id: evidence.chunk_id,
      start_char: evidence.start_char,
      end_char: evidence.end_char,
      project_ids: [projectId],
      tags: ["semantic-e2e"],
    },
  })
  expect(projectEvidence.ok()).toBeTruthy()
  const rebuilt = await page.request.post("/api/v1/semantic/rebuild")
  expect(rebuilt.ok()).toBeTruthy()

  await page.goto(`/search?q=${encodeURIComponent("grounded claims evidence")}&mode=hybrid&project_id=${projectId}`)
  await expect(page.getByText(/requested hybrid · effective hybrid/)).toBeVisible()
  await expect(page.locator(".search-result").first()).toBeVisible()
  await expectAccessible(page)

  await page.goto("/assistant")
  await page.getByLabel("Project scope").selectOption(projectId)
  await page.getByLabel("Question").fill("What evidence supports grounded claims?")
  await page.getByRole("button", { name: "Ask with evidence" }).click()
  await expect(page.getByText("The retrieved workspace evidence directly addresses the question.")).toBeVisible()
  await expect(page.locator(".citation-card").first()).toBeVisible()
  await expectAccessible(page)
  await page.locator(".citation-card").first().click()
  await expect(page.getByRole("heading", { name: "Library" })).toBeVisible()

  await page.goto(`/projects/${projectId}?tab=claims`)
  await page.getByPlaceholder("Add a falsifiable claim…").fill(
    "ResearchInfra exact browser evidence text.",
  )
  await page.getByRole("button", { name: "Add claim" }).click()
  await expect(
    page.getByRole("heading", { name: "ResearchInfra exact browser evidence text." }),
  ).toBeVisible()
  await page.getByRole("button", { name: "Find evidence" }).click()
  await expect(page.getByText("Ranked suggestions · human review required")).toBeVisible()
  await page.getByRole("button", { name: "Attach reviewed suggestion" }).first().click()
  await expectAccessible(page)

  await page.goto(`/projects/${projectId}?tab=paper`)
  await page.getByRole("button", { name: "Extract candidate claims" }).click()
  await expect(page.getByText("Nothing becomes canonical until you accept it.")).toBeVisible()
  await page.getByRole("button", { name: "Accept claim" }).first().click()
  await expect(page.getByText("Nothing becomes canonical until you accept it.")).toHaveCount(0)

  await page.goto("/library?type=documents")
  const comparisonChecks = page.getByRole("checkbox", { name: /for comparison/ })
  await expect(comparisonChecks).toHaveCount(2)
  await comparisonChecks.nth(0).check()
  await comparisonChecks.nth(1).check()
  await page.getByRole("button", { name: "Compare 2" }).click()
  await expect(page.getByRole("heading", { name: "Literature comparison" })).toBeVisible()
  const cells = page.locator(".comparison-table tbody td")
  for (let index = 0; index < await cells.count(); index += 1) {
    const cell = cells.nth(index)
    const value = (await cell.locator("p").innerText()).trim()
    if (value !== "Insufficient evidence") {
      await expect(cell.getByRole("link", { name: /View source/ })).toBeVisible()
    }
  }
  await expect(page.getByText("Insufficient evidence").first()).toBeVisible()
  await expectAccessible(page)
})
