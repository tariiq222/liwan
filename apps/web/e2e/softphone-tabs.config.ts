import { defineConfig } from '@playwright/test'

/** Local fake registration service only; does not start Nuxt, Odoo or a PBX. */
export default defineConfig({
  testDir: '.',
  testMatch: 'softphone-tabs.spec.ts',
  workers: 1,
  reporter: 'list',
  use: { headless: true },
})
