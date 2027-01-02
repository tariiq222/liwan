import { defineConfig } from '@playwright/test'

const baseURL = process.env.E2E_BASE_URL ?? 'http://localhost:3000'
// The daily QA run reads outcomes: one JSON file per Playwright process, and one retry to tell flaky from failed.
const reportDir = process.env.E2E_REPORT_DIR

export default defineConfig({
  testDir: './e2e',
  timeout: 30_000,
  // A stray test.only would make a CI stage run one test and pass.
  forbidOnly: !!process.env.CI,
  // The e2e suites share one Odoo backend; parallel logins are flaky, so run serially.
  workers: 1,
  // The /api/v1 proxy refuses a write that is not same-origin (AUDIT-023). A browser marks its own requests;
  // `page.request` and API contexts send no fetch metadata, so they carry the Origin a browser page would.
  use: { baseURL, locale: 'ar-SA', extraHTTPHeaders: { origin: new URL(baseURL).origin } },
  retries: reportDir ? 1 : 0,
  reporter: reportDir ? [['list'], ['json', { outputFile: `${reportDir}/playwright-${process.pid}.json` }]] : 'list',
})
