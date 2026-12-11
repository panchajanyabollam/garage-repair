import { defineConfig, devices } from "@playwright/test";

// Phase 6 acceptance (BUILD_SPEC 20): runs against a running stack (`make up` or local api + `next dev`).
// E2E_DEMO holds the JSON printed by `python -m app.cli demo-data --tenant acme`.
export default defineConfig({
  testDir: "./e2e",
  timeout: 30_000,
  retries: process.env.CI ? 1 : 0,
  workers: 1,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    trace: "off",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] }, testIgnore: /tech\.spec/ },
    { name: "phone", use: { ...devices["Pixel 7"] }, testMatch: /tech\.spec/, dependencies: ["desktop"] },
  ],
});
