// The screen reader run (screen-reader.spec.ts): one visible browser, one
// test at a time, because there is one screen reader and one keyboard.
import { defineConfig, devices } from '@playwright/test';

const URL = 'http://127.0.0.1:8080/interactive/';

export default defineConfig({
  testDir: '.',
  workers: 1,
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  timeout: 15 * 60_000,
  reporter: [['list'], ['../reporters/parked-tests.ts'], ['../reporters/csp-guard.ts']],
  // No screenshots: in WebKit, taking one on failure adds a style the CSP
  // refuses, and csp-guard then reports a second, false failure.
  use: { baseURL: URL, headless: false, actionTimeout: 15_000, screenshot: 'off' },
  projects: [
    process.platform === 'darwin'
      ? { name: 'voiceover-webkit', use: { ...devices['Desktop Safari'] } }
      : { name: 'nvda-chromium', use: { ...devices['Desktop Chrome'] } },
  ],
  webServer: { command: 'node server.mjs', url: URL, timeout: 60_000 },
});
