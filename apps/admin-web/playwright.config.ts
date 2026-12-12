// Browser end-to-end tests (MVP-1 slice 10b; docs/adr/0007-admin-web-frontend.md, R-66, R-71). Chromium only,
// against the production build served by the API on one origin (apps/api/tests/e2e_server.py, test mode, synthetic
// fixture). Traces, screenshots and videos are off: they would record requests, the session cookie and the CSRF
// token. Run `pnpm run build` first; QMS_E2E_PYTHON names the Python that has the API installed.
// The record actions (MVP-3 slice 8, R-123) approve and review the fixture's own records, which the read-only record
// test (records.spec.ts) shows as they were loaded; so their test file runs as its own project against a second
// server of its own (the next port), started fresh like the first, and no test depends on the order of the files.
import { defineConfig, devices } from "@playwright/test";

declare const process: { env: Record<string, string | undefined> };

const port = process.env.QMS_E2E_PORT ?? "8777";
const actionsPort = String(Number(port) + 1);
const python = process.env.QMS_E2E_PYTHON ?? "python";
const ACTIONS = /recordActions\.spec\.ts$/;

const server = (p: string) => ({
  command: `"${python}" tests/e2e_server.py`,
  cwd: "../api",
  url: `http://127.0.0.1:${p}/api/v1/health`,
  env: { QMS_E2E_PORT: p },
  reuseExistingServer: false,
  timeout: 60_000,
});

export default defineConfig({
  testDir: "e2e",
  workers: 1,
  retries: 0,
  forbidOnly: Boolean(process.env.CI),
  reporter: "list",
  use: { trace: "off", screenshot: "off", video: "off" },
  projects: [
    { name: "chromium", testIgnore: ACTIONS,
      use: { ...devices["Desktop Chrome"], baseURL: `http://127.0.0.1:${port}` } },
    { name: "record-actions", testMatch: ACTIONS,
      use: { ...devices["Desktop Chrome"], baseURL: `http://127.0.0.1:${actionsPort}` } },
  ],
  webServer: [server(port), server(actionsPort)],
});
