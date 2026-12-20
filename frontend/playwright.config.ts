import { defineConfig, devices } from "@playwright/test";

// Runs against a running stack (docker compose up, or `make dev`): WEB_URL defaults to the compose port.
export default defineConfig({
  testDir: "e2e",
  timeout: 30_000,
  // A dev server compiles each route on first request; production images answer well inside this.
  expect: { timeout: 15_000 },
  workers: 2,
  retries: process.env.CI ? 1 : 0,
  use: { baseURL: process.env.WEB_URL ?? "http://localhost:3104", trace: "retain-on-failure" },
  projects: [
    {
      name: "chromium",
      // Locally, reuse the installed Google Chrome; CI installs Playwright's Chromium.
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1440, height: 900 },
        ...(process.env.CI ? {} : { channel: "chrome" }),
      },
    },
  ],
});
