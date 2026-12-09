import { defineConfig, devices } from "@playwright/test";
import path from "node:path";

// Expects Postgres, Dragonfly and Qdrant running (docker compose up -d postgres
// dragonfly qdrant) with migrations applied. Starts the API and the web app
// unless E2E_BASE_URL points at an already running stack.
const PORT = Number(process.env.E2E_PORT ?? 3071);
const API_PORT = Number(process.env.E2E_API_PORT ?? 8702);
const external = !!process.env.E2E_BASE_URL;
const python = process.env.PYTHON ?? path.resolve(__dirname, "../../.venv/bin/python");

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  fullyParallel: true,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["list"]] : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? `http://localhost:${PORT}`,
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: external
    ? undefined
    : [
        {
          command: `${python} -m uvicorn vap.api.app:app --port ${API_PORT}`,
          cwd: "../..",
          url: `http://127.0.0.1:${API_PORT}/api/health`,
          env: { SIGNUP_LIMIT_PER_HOUR: "1000" },
          reuseExistingServer: !process.env.CI,
        },
        {
          command: process.env.CI ? `npx next start -p ${PORT}` : `npx next dev -p ${PORT}`,
          url: `http://localhost:${PORT}/login`,
          env: { API_ORIGIN: `http://127.0.0.1:${API_PORT}` },
          reuseExistingServer: !process.env.CI,
          timeout: 120_000,
        },
      ],
});
