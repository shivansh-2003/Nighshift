import { defineConfig } from "@playwright/test";

// Needs the API on :8000 (cd ../web-service && uv run fastapi dev). Starts the web app itself.
export default defineConfig({
  testDir: "e2e",
  use: { baseURL: process.env.WEB_URL ?? "http://localhost:3000", trace: "retain-on-failure" },
  webServer: process.env.WEB_URL ? undefined : { command: "pnpm dev", url: "http://localhost:3000/sign-in", reuseExistingServer: true, timeout: 120_000 },
});
