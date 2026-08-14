import { defineConfig, devices } from "@playwright/test"

const qaRoot = "/tmp/researchinfra-playwright"
const serverCommand = process.env.CI
  ? "python -m uvicorn researchinfra.web.dev:create_app_from_env --factory --host 127.0.0.1 --port 8766"
  : "conda run -n researchinfra python -m uvicorn researchinfra.web.dev:create_app_from_env --factory --host 127.0.0.1 --port 8766"

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  timeout: 45_000,
  expect: { timeout: 8_000 },
  globalSetup: "./e2e/global.setup.ts",
  reporter: [["list"], ["html", { outputFolder: "playwright-report", open: "never" }]],
  outputDir: "test-results",
  use: {
    baseURL: "http://127.0.0.1:8766",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "retain-on-failure",
    colorScheme: "light",
  },
  projects: [
    { name: "chromium", testIgnore: /visual\.spec\.ts/, use: { ...devices["Desktop Chrome"], channel: "chromium" } },
    { name: "visual", testMatch: /visual\.spec\.ts/, use: { ...devices["Desktop Chrome"], channel: "chromium" } },
  ],
  webServer: {
    command: serverCommand,
    cwd: "..",
    url: "http://127.0.0.1:8766/api/v1/launcher/status",
    reuseExistingServer: false,
    timeout: 30_000,
    env: {
      RESEARCHINFRA_PREFERENCES_DIR: `${qaRoot}/preferences`,
      RESEARCHINFRA_LAUNCHER_ENABLED: "1",
      RESEARCHINFRA_WORKSPACE: "",
      RESEARCHINFRA_TEST_EMBEDDINGS: "deterministic",
      RESEARCHINFRA_TEST_CHAT: "deterministic",
      RESEARCHINFRA_ENABLE_FAKE_AGENT: "1",
    },
  },
})
