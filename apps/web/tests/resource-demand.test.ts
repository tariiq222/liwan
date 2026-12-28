import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { transform } from 'esbuild'
import { describe, expect, it } from 'vitest'

async function loadConfig() {
  const url = new URL('../nuxt.config.ts', import.meta.url)
  const { code } = await transform(readFileSync(url, 'utf8'), {
    loader: 'ts',
    format: 'cjs',
    define: { 'import.meta.url': JSON.stringify(url.href) },
  })
  const context = {
    module: { exports: {} as any },
    process: { env: {} },
    URL,
    defineNuxtConfig: (value: unknown) => value,
    // Locale discovery is independent of the build's resource and link policies.
    require: (name: string) => name === 'node:url'
      ? { fileURLToPath: () => '/unused/locales' }
      : { discoverLocaleFiles: () => ({ ar: [], en: [] }) },
  }
  runInNewContext(code, context)
  return context.module.exports.default
}

describe('customer resource demand', () => {
  it('keeps SSR and direct-route resource graphs while disabling speculative prefetch flags', async () => {
    const config = await loadConfig()
    // Representative normalized build manifest: entry/shared resources, the SSR
    // route and a route opened later by navigation or a direct/shared URL.
    const manifest = {
      'entry.ts': { file: 'entry.js', isEntry: true, imports: ['shared.ts'], dynamicImports: ['tasks.vue', 'reports.vue'], module: true, resourceType: 'script', preload: true, prefetch: true },
      'shared.ts': { file: 'shared.js', css: ['shared.css'], module: true, resourceType: 'script', preload: true, prefetch: true },
      'tasks.vue': { file: 'tasks.js', css: ['tasks.css'], imports: ['shared.ts'], module: true, resourceType: 'script', preload: true, prefetch: true },
      'reports.vue': { file: 'reports.js', isDynamicEntry: true, css: ['reports.css'], assets: ['reports.svg'], imports: ['shared.ts'], module: true, resourceType: 'script', preload: true, prefetch: true },
      'shared.css': { file: 'shared.css', resourceType: 'style', preload: true, prefetch: true },
      'tasks.css': { file: 'tasks.css', resourceType: 'style', preload: true, prefetch: true },
      'reports.css': { file: 'reports.css', resourceType: 'style', preload: true, prefetch: true },
      'reports.svg': { file: 'reports.svg', resourceType: 'image', mimeType: 'image/svg+xml', prefetch: true },
    }
    const original = structuredClone(manifest)
    config.hooks['build:manifest']?.(manifest)

    // Only hint eligibility changes. Preserve every resource and loading edge,
    // including the dynamic route's scripts, CSS and assets for first use.
    expect(manifest).toEqual({
      'entry.ts': { ...original['entry.ts'], prefetch: false },
      'shared.ts': { ...original['shared.ts'], prefetch: false },
      'tasks.vue': { ...original['tasks.vue'], prefetch: false },
      'reports.vue': { ...original['reports.vue'], prefetch: false },
      'shared.css': { ...original['shared.css'], prefetch: false },
      'tasks.css': { ...original['tasks.css'], prefetch: false },
      'reports.css': { ...original['reports.css'], prefetch: false },
      'reports.svg': { ...original['reports.svg'], prefetch: false },
    })
  })

  it('preserves the manifest graph and explicit preload choices', async () => {
    const config = await loadConfig()
    const manifest = {
      'entry.ts': { file: 'entry.js', isEntry: true, module: true, preload: true, prefetch: true, dynamicImports: ['optional.ts'] },
      'optional.ts': { file: 'optional.js', module: true, resourceType: 'script', preload: false, prefetch: true, css: ['optional.css'], assets: ['optional.svg', 'optional.woff2'] },
      'optional.css': { file: 'optional.css', resourceType: 'style', preload: false, prefetch: false },
      'optional.svg': { file: 'optional.svg', resourceType: 'image', mimeType: 'image/svg+xml', preload: false, prefetch: false },
      'optional.woff2': { file: 'optional.woff2', resourceType: 'font', mimeType: 'font/woff2' },
    }
    const original = structuredClone(manifest)
    config.hooks['build:manifest']?.(manifest)

    expect(manifest).toEqual({
      'entry.ts': { ...original['entry.ts'], prefetch: false },
      'optional.ts': { ...original['optional.ts'], prefetch: false },
      'optional.css': { ...original['optional.css'], prefetch: false },
      'optional.svg': { ...original['optional.svg'], prefetch: false },
      'optional.woff2': { ...original['optional.woff2'], prefetch: false },
    })
  })

  it('enables interaction prefetch without visibility prefetch by default', async () => {
    const config = await loadConfig()
    // NuxtLink and ULink use these defaults unless their public props override them.
    expect(config.experimental?.defaults?.nuxtLink).toEqual({
      prefetch: true,
      prefetchOn: { visibility: false, interaction: true },
    })
  })
})
