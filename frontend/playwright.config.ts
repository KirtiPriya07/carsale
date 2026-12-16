import { defineConfig } from "@playwright/test";

/**
 * Browser E2E. Chromium runs with a FAKE microphone so the real WebRTC path is exercised:
 * browser -> /api/realtime/calls (our server) -> OpenAI -> sideband tools -> UI WebSocket -> screen.
 * Requires: backend on 127.0.0.1:8010 (seeded DB) and the frontend on localhost:3000 (`npm run dev|start`).
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000,
  expect: { timeout: 30_000 },
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: "http://localhost:3000",
    permissions: ["microphone"],
    launchOptions: {
      args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--autoplay-policy=no-user-gesture-required"],
    },
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
});
