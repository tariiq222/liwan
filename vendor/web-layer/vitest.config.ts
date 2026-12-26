import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vitest/config'

const web = (path: string) => fileURLToPath(new URL(`../../apps/web/${path}`, import.meta.url))

// The layer is built into apps/web, so its sources import the app's own modules through Nuxt's aliases (`~` is app/, `~~` is the root).
export default defineConfig({
  resolve: { alias: [{ find: /^~~\//, replacement: web('') }, { find: /^~\//, replacement: web('app/') }] },
  test: { environment: 'node', include: ['tests/**/*.test.ts'] },
})
