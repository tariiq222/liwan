import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { runInNewContext } from 'node:vm'
import type { StorybookConfig } from '@storybook/vue3-vite'
import { transform } from 'esbuild'
import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { discoverLocaleFiles } from '@liwan/ui/i18n/localeFiles'
import * as nuxtShims from '../.storybook/nuxt-shims'

// The i18n plugin comes from the real Storybook config; the unrelated component
// scanner and UI plugins need no Nuxt-generated files or Vue transforms here.
vi.mock('../.storybook/nuxt-imports.mjs', () => ({ buildNuxtImports: async () => ({ imports: [], components: {}, report: { missing: [] } }) }))
vi.mock('@nuxt/ui/vite', () => ({ default: () => ({ name: 'test-ui' }) }))
vi.mock('@vitejs/plugin-vue', () => ({ default: () => ({ name: 'test-vue' }) }))

const webRoot = fileURLToPath(new URL('..', import.meta.url))
const read = (path: string) => JSON.parse(readFileSync(path, 'utf8'))

async function storybookMessages() {
  // Load the real Node config at runtime without adding Nuxt's config files to
  // the browser app's TypeScript program.
  const { default: config } = await vi.importActual<{ default: Pick<StorybookConfig, 'viteFinal'> }>('../.storybook/main')
  const viteFinal = config.viteFinal as (config: object, context: { configType: 'PRODUCTION' }) => Promise<{ plugins: { name: string; load?: (id: string) => string }[] }>
  const vite = await viteFinal({}, { configType: 'PRODUCTION' })
  const plugin = vite.plugins.find(plugin => plugin.name === 'liwan:i18n-messages')!
  const source = plugin.load!('\0virtual:liwan-i18n')
  const { code } = await transform(source, { loader: 'js', format: 'cjs' })
  const context = { module: { exports: {} as { default: Record<string, Record<string, any>>; locales: object[] } }, require: read }
  runInNewContext(code, context)
  return { source, ...context.module.exports }
}

describe('Storybook standalone locales', () => {
  it('loads every paired app dictionary, retaining layer messages and locale metadata', async () => {
    const { source, default: messages, locales } = await storybookMessages()
    const files = discoverLocaleFiles(join(webRoot, 'i18n/locales'))
    for (const code of ['ar', 'en']) {
      // These labels previously rendered as raw keys in mobile stories, although
      // the Nuxt startup locale correctly contains only common.json.
      expect(messages[code]!.finance?.partners.banks.title).toBe(read(join(webRoot, `i18n/locales/${code}/finance.json`)).finance.partners.banks.title)
      expect(messages[code]!.hrPayroll?.title).toBe(read(join(webRoot, `i18n/locales/${code}/hr-payroll.json`)).hrPayroll.title)
      expect(messages[code]!.app.cancel).toBe(read(join(webRoot, `../../packages/ui/i18n/locales/${code}/ui.json`)).app.cancel)
      expect(messages[code]!.app.listSeparator).toBe(read(join(webRoot, `i18n/locales/${code}/common.json`)).app.listSeparator)
      expect(messages[code]!.commercial.invoice.number).toBe(read(join(webRoot, `../../packages/commercial-ui/i18n/locales/${code}/commercial.json`)).commercial.invoice.number)
      const imports = [...source.matchAll(/^import \w+ from "([^"]+)"/gm)].map(match => match[1]!)
      expect(imports.filter(path => path.startsWith(join(webRoot, `i18n/locales/${code}/`)))).toEqual(files[code]!.map(file => join(webRoot, 'i18n/locales', file)))
    }
    expect(locales).toEqual([{ code: 'ar', language: 'ar-SA', dir: 'rtl' }, { code: 'en', language: 'en', dir: 'ltr' }])
  })

  it('dispatches Nuxt language choices to the registered preview setter', async () => {
    const locale = ref('ar')
    nuxtShims.__setLocaleSetter(async code => { locale.value = code })
    await nuxtShims.useNuxtApp().$liwanSetLocale('en')
    expect(locale.value).toBe('en')
    await nuxtShims.useNuxtApp().$liwanSetLocale('ar')
    expect(locale.value).toBe('ar')
  })
})
