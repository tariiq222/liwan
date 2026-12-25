import { readFileSync } from 'node:fs'
import ts from 'typescript'
import { ref } from 'vue'
import { describe, expect, it } from 'vitest'

function load(server: boolean, options: { demoSiteUrl?: string, demoExpiredUrl?: string, tenantId?: string } = {}) {
  const source = readFileSync(new URL('../useDemoSiteUrls.ts', import.meta.url), 'utf8')
    .replaceAll('import.meta.server', String(server)).replace(/^export /gm, '')
  const code = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
  const bindings = {
    useState: (_key: string, init: () => unknown) => ref(init()),
    useRuntimeConfig: () => options,
    useRequestEvent: () => ({ context: { tenant: options.tenantId ? { tenantId: options.tenantId } : null } }),
  }
  return new Function(...Object.keys(bindings), `${code}\nreturn { useDemoSiteUrls, useDemoHost }`)(...Object.values(bindings)) as {
    useDemoSiteUrls: () => { value: { siteUrl: string | null, expiredUrl: string | null } }
    useDemoHost: () => { value: boolean }
  }
}

describe('the site addresses of a demo', () => {
  const urls = { demoSiteUrl: 'https://site.example/demo', demoExpiredUrl: 'https://site.example/demo-expired' }

  it('carries the two configured addresses, read on the server only', () => {
    expect(load(true, urls).useDemoSiteUrls().value).toEqual({ siteUrl: urls.demoSiteUrl, expiredUrl: urls.demoExpiredUrl })
    expect(load(false, urls).useDemoSiteUrls().value).toEqual({ siteUrl: null, expiredUrl: null })
  })

  it.each(['', '/demo', '//site.example/demo', 'http://site.example/demo', 'javascript:alert(1)'])('accepts only an absolute https address, not %j', value => {
    expect(load(true, { demoSiteUrl: value, demoExpiredUrl: value }).useDemoSiteUrls().value).toEqual({ siteUrl: null, expiredUrl: null })
  })
})

describe('the demo host', () => {
  it('is the verified tenant binding of a demo workspace, decided on the server', () => {
    expect(load(true, { tenantId: 'demo_0123456789ab' }).useDemoHost().value).toBe(true)
    expect(load(false, { tenantId: 'demo_0123456789ab' }).useDemoHost().value).toBe(false)
  })

  it.each([undefined, 'acme', 'demo_012', 'demo_0123456789ab_x'])('is not %j', tenantId => {
    expect(load(true, { tenantId }).useDemoHost().value).toBe(false)
  })
})
