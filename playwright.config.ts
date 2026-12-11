import { defineConfig, devices } from "@playwright/test"

/**
 * P6.20 smoke test. Runs against an already running stack
 * (`docker compose -f deploy/docker-compose.yml up`), so there is no webServer block.
 *
 *   E2E_BASE_URL         default http://localhost:3000
 *   E2E_DOCTOR_EMAIL     seeded demo doctor login (from .env, never hard-coded)
 *   E2E_DOCTOR_PASSWORD
 *   E2E_DOCTOR_NAME      optional: book this recommended doctor so the doctor login sees it
 *
 * Browsers: set PLAYWRIGHT_BROWSERS_PATH (e.g. to a cache dir on the data drive) before
 * `npx playwright install chromium`.
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000,
  expect: { timeout: 30_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: process.env.E2E_BASE_URL || "http://localhost:3000",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
})
