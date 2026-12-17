import { describe, expect, it } from 'vitest'
import { buildNuxtImports } from '../.storybook/nuxt-imports.mjs'

// Storybook fails to build when app code calls a Nuxt runtime API with no provider; pin the same
// report here so a new call is caught before building Storybook.
describe('storybook nuxt imports', () => {
  it('covers every Nuxt runtime API the app calls', async () => {
    const { imports, report } = await buildNuxtImports()
    expect(report.missing).toEqual([])
    // useAppConfig comes from @nuxt/ui's Vue auto-imports, which read the app config main.ts
    // builds from packages/ui/app/app.config.ts; injecting it from the shim too would duplicate it.
    expect(report.providedByNuxtUi).toContain('useAppConfig')
    const shim = imports.find(entry => entry.from.endsWith('.storybook/nuxt-shims.ts'))
    expect(shim?.imports).not.toContain('useAppConfig')
  })
})
