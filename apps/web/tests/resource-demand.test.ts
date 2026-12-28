import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { transform } from 'esbuild'
import { normalizeViteManifest, precomputeDependencies } from 'vue-bundle-renderer'
import { createRendererContext, renderResourceHints, renderScripts, renderStyles } from 'vue-bundle-renderer/runtime'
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
  it('keeps required SSR scripts, styles and preloads while omitting off-route speculative hints', async () => {
    const config = await loadConfig()
    const manifest = normalizeViteManifest({
      'entry.ts': { file: 'entry.js', isEntry: true, imports: ['shared.ts'], dynamicImports: ['tasks.vue', 'reports.vue'] },
      'shared.ts': { file: 'shared.js', css: ['shared.css'] },
      'tasks.vue': { file: 'tasks.js', css: ['tasks.css'], imports: ['shared.ts'] },
      'reports.vue': { file: 'reports.js', css: ['reports.css'], assets: ['reports.svg'] },
    })
    // The same normalized manifest and precomputation path used by the pinned Nuxt build.
    config.hooks['build:manifest']?.(manifest)
    const renderer = createRendererContext({
      precomputed: precomputeDependencies(manifest),
      buildAssetsURL: file => `/_nuxt/${file}`,
    })
    const ssr = { modules: new Set(['tasks.vue']) }
    const hints = renderResourceHints(ssr, renderer)

    expect(hints).not.toContain('rel="prefetch"')
    for (const file of ['entry.js', 'shared.js', 'tasks.js']) {
      expect(hints).toContain(`href="/_nuxt/${file}"`)
    }
    expect(hints).not.toContain('reports.')
    expect(renderScripts(ssr, renderer)).toContain('src="/_nuxt/entry.js"')
    expect(renderStyles(ssr, renderer)).toContain('href="/_nuxt/tasks.css"')
    expect(renderStyles(ssr, renderer)).toContain('href="/_nuxt/shared.css"')

    // A direct/shared URL for a previously off-route page still gets its own resources.
    const reportSsr = { modules: new Set(['reports.vue']) }
    const reportHints = renderResourceHints(reportSsr, renderer)
    expect(reportHints).toContain('href="/_nuxt/reports.js"')
    expect(renderStyles(reportSsr, renderer)).toContain('href="/_nuxt/reports.css"')
    expect(reportHints).not.toContain('rel="prefetch"')
  })

  it('preserves the manifest graph and explicit preload choices', async () => {
    const config = await loadConfig()
    const manifest = normalizeViteManifest({
      'entry.ts': { file: 'entry.js', isEntry: true, dynamicImports: ['optional.ts'] },
      'optional.ts': { file: 'optional.js', preload: false, css: ['optional.css'], assets: ['optional.svg'] },
    })
    const original = structuredClone(manifest)
    config.hooks['build:manifest']?.(manifest)

    for (const [id, resource] of Object.entries(manifest)) {
      expect(resource).toEqual({ ...original[id], prefetch: false })
    }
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
