import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: './e2e',
  reporter: [['list'], ['html', { outputFolder: 'playwright-report', open: 'never' }], ['json', { outputFile: 'test-results/e2e-results.json' }], ['junit', { outputFile: 'test-results/e2e-results.xml' }], ['./e2e/artifact-reporter.ts']],
  outputDir: 'test-results',
  use: { baseURL: 'http://127.0.0.1:4173', ...devices['Desktop Chrome'], channel: 'chrome', screenshot: 'on', trace: 'retain-on-failure' },
  webServer: [
    { command: 'npx vite --host 127.0.0.1 --port 4173 --strictPort', url: 'http://127.0.0.1:4173', reuseExistingServer: false },
  ],
  globalSetup: './e2e/global-setup.ts',
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'], channel: 'chrome' } },
  ],
})
