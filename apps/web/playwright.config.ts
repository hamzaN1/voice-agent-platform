import { defineConfig, devices } from "@playwright/test";
import path from "node:path";

// Expects Postgres, Dragonfly and Qdrant running (docker compose up -d postgres
// dragonfly qdrant) with migrations applied. Starts the API and the web app
// unless E2E_BASE_URL points at an already running stack.
const PORT = Number(process.env.E2E_PORT ?? 3071);
const API_PORT = Number(process.env.E2E_API_PORT ?? 8702);
const VOICE_PORT = Number(process.env.E2E_VOICE_PORT ?? 8703);
const external = !!process.env.E2E_BASE_URL;
const python = process.env.PYTHON ?? path.resolve(__dirname, "../../.venv/bin/python");

export default defineConfig({
  testDir: "./e2e",
  // Serial: under parallel load the `next dev` proxy can drop requests to the API.
  workers: 1,
  timeout: 90_000,
  // `next dev` compiles each route on first visit, which can take several seconds.
  expect: { timeout: process.env.CI ? 10_000 : 20_000 },
  fullyParallel: true,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["list"]] : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? `http://localhost:${PORT}`,
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        permissions: ["microphone"],
        // A synthetic microphone, so test calls can run headless.
        launchOptions: { args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] },
      },
    },
  ],
  webServer: external
    ? undefined
    : [
        {
          command: `${python} -m uvicorn vap.api.app:app --port ${API_PORT}`,
          cwd: "../..",
          url: `http://127.0.0.1:${API_PORT}/api/health`,
          env: {
            SIGNUP_LIMIT_PER_HOUR: "1000",
            // Knowledge jobs run in the API process; lexical embedder (no model download).
            JOBS_MODE: "inline",
            EMBEDDER: "hash",
            QDRANT_COLLECTION: "knowledge_e2e",
          },
          reuseExistingServer: !process.env.CI,
        },
        {
          // Voice runtime with provider keys blanked: test calls exercise the
          // whole browser path and stop at "providers not configured" (no cost).
          command: `${python} -m vap.voice.server`,
          cwd: "../..",
          url: `http://127.0.0.1:${VOICE_PORT}/health`,
          env: {
            AGENT_HTTP_PORT: String(VOICE_PORT),
            AGENT_AUDIOSOCKET_PORT: String(VOICE_PORT + 1),
            DEEPGRAM_API_KEY: "",
            ANTHROPIC_API_KEY: "",
          },
          reuseExistingServer: !process.env.CI,
        },
        {
          command: process.env.CI ? `npx next start -p ${PORT}` : `npx next dev -p ${PORT}`,
          url: `http://localhost:${PORT}/login`,
          env: { API_ORIGIN: `http://127.0.0.1:${API_PORT}`, VOICE_ORIGIN: `http://127.0.0.1:${VOICE_PORT}` },
          reuseExistingServer: !process.env.CI,
          timeout: 120_000,
        },
      ],
});
