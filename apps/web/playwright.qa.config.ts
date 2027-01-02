import { defineConfig } from '@playwright/test'

// The daily QA exploration (.github/workflows/daily-qa.yml), run by deploy/ci/e2e-odoo.sh on its scratch stack.
// No trace, video or report: the repository is public and only outcomes are kept.
export default defineConfig({
  testDir: './e2e/daily',
  testMatch: '*.qa.ts',
  forbidOnly: !!process.env.CI,
  timeout: 90_000,
  workers: 1,
  reporter: 'list',
})
