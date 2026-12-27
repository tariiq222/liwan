import { readFileSync } from 'node:fs'
import ts from 'typescript'
import { afterEach, expect, it, vi } from 'vitest'
import * as contracts from '@liwan/contracts'
import * as formFeedback from '../../utils/formFeedback'
import * as contentDisposition from '../../utils/contentDisposition'
import * as tenantSuspension from '../../utils/tenantSuspension'

// Execute the real composable's SSR branch with the same request-only auto imports Nuxt supplies.
const source = readFileSync(new URL('../useApi.ts', import.meta.url), 'utf8').replaceAll('import.meta.server', 'true')
const code = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText
function fixture(trusted = true) {
  const privateHeaders = { host: 'tenant.example', 'x-liwan-proxy-token': 'private-hop', 'x-liwan-release-fence': 'fence' }
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key, te: () => false, locale: { value: 'en' } }))
  vi.stubGlobal('useNuxtData', () => ({ data: { value: { company: { id: 5 } } } }))
  vi.stubGlobal('useRequestEvent', () => ({ context: trusted ? { tenant: {} } : {} }))
  vi.stubGlobal('useRequestHeaders', (names: string[]) => names.includes('cookie') ? { cookie: 'session=ssr' } : privateHeaders)
  const fetch = vi.fn().mockResolvedValue({ items: [], total: 0 })
  vi.stubGlobal('$fetch', fetch)
  const exports: { useApi?: () => { $api: (path: string) => Promise<unknown> } } = {}
  const modules: Record<string, unknown> = {
    '../lib/sessionQueryScope': {}, '@liwan/contracts': contracts, '../utils/formFeedback': formFeedback,
    '../utils/contentDisposition': contentDisposition, '../utils/tenantSuspension': tenantSuspension,
  }
  new Function('require', 'exports', code)((name: string) => modules[name], exports)
  return { fetch, api: exports.useApi!() }
}
afterEach(() => { vi.unstubAllGlobals(); tenantSuspension.clearSessionEnd() })

it.each(['/api/ai/memory', '/api/ai/config', '/api/ai/company-memory'])('forwards SSR session and trusted hop identity only to strict AI BFF route %s', async (path) => {
  const { fetch, api } = fixture()
  await api.$api(path)
  expect(fetch.mock.calls[0]?.[1].headers).toEqual({ cookie: 'session=ssr', host: 'tenant.example', 'x-liwan-proxy-token': 'private-hop', 'x-liwan-release-fence': 'fence', 'X-Liwan-Expected-Company-Id': '5' })
})
it('does not forward unvalidated private hop headers', async () => {
  const { fetch, api } = fixture(false)
  await api.$api('/api/ai/memory')
  expect(fetch.mock.calls[0]?.[1].headers).toEqual({ cookie: 'session=ssr', 'X-Liwan-Expected-Company-Id': '5' })
})
it.each(['https://external.example/api/ai/memory', '//external.example/api/ai/memory', '/api/ai/../memory', '/api/ai/%2e%2e/memory', '/api/ai/./memory', '/api/ai/memory?q=x', '/api/ai//memory', '/api/other/memory'])('does not forward SSR private identity to %s', async (path) => {
  const { fetch, api } = fixture()
  await api.$api(path)
  expect(fetch.mock.calls[0]?.[1].headers).toEqual({})
})
