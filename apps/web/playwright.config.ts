import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  use: { baseURL: process.env.MIPRISM_E2E_ORIGIN || "http://127.0.0.1:18082", ...devices["Desktop Chrome"] },
  workers: 1,
  retries: 0,
});
