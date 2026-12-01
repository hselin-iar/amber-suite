import { defineConfig, devices } from "@playwright/test";

/**
 * The console's four flows (DOC2-overall §2.14) against the real A8 HTTP app with the toy
 * coordinator and labelled stand-ins (`tests/e2e/server.py`), through the production build.
 * `make ui-e2e` builds first; both servers bind 127.0.0.1 only.
 */
const API_PORT = 8766;
const UI_PORT = 3100;

export default defineConfig({
  testDir: "e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 60_000,
  reporter: [["list"]],
  use: {
    baseURL: `http://127.0.0.1:${UI_PORT}`,
    trace: "retain-on-failure",
    viewport: { width: 1440, height: 960 },
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 960 } } }],
  webServer: [
    {
      command: `uv run --frozen python -m tests.e2e.server --port ${API_PORT}`,
      cwd: "..",
      url: `http://127.0.0.1:${API_PORT}/v1/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: `npx next start --port ${UI_PORT} --hostname 127.0.0.1`,
      url: `http://127.0.0.1:${UI_PORT}/`,
      reuseExistingServer: false,
      timeout: 60_000,
      env: {
        AMBER_API_URL: `http://127.0.0.1:${API_PORT}`,
        AMBER_API_KEY: "e2e-key",
        NEXT_TELEMETRY_DISABLED: "1",
      },
    },
  ],
});

export const API = `http://127.0.0.1:${API_PORT}`;
