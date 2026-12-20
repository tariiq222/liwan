import { defineConfig } from 'vitest/config'

// The agreements acceptance suite needs a scratch Odoo tenant no CI stage provisions;
// it runs on demand with `npm -w apps/control-plane run test:agreements-acceptance`.
export default defineConfig({
  test: {
    exclude: ['**/node_modules/**', '**/dist/**', '**/agreements-acceptance.live.test.ts'],
  },
})
