import { afterEach, describe, expect, it, vi } from 'vitest'

async function preload(locale: string, options: { route?: string, cdn?: string, useCdn?: boolean } = {}) {
  const head = vi.fn()
  vi.stubGlobal('defineNuxtPlugin', (plugin: unknown) => plugin)
  vi.stubGlobal('useHead', head)
  vi.stubGlobal('useRuntimeConfig', () => ({ app: { cdnURL: options.cdn ?? '' } }))
  vi.stubGlobal('__I18N_SERVER_ROUTE__', options.route ?? '/workspace/_i18n')
  vi.stubGlobal('__I18N_LOCALE_HASHES__', { ar: 'arhash', en: 'enhash' })
  vi.stubGlobal('__I18N_CDN__', options.useCdn ?? false)
  const plugin = (await import('../locale-message-preload.server')).default as unknown as {
    dependsOn: string[]
    setup: (app: unknown) => void
  }
  plugin.setup({ $i18n: { locale: { value: locale } } })
  return { plugin, head, links: head.mock.calls[0]?.[0]?.link ?? [] }
}

describe('server locale message discovery', () => {
  afterEach(() => { vi.unstubAllGlobals(); vi.resetModules() })

  it.each(['ar', 'en'])('preloads only active %s messages with the current hash and base path', async (locale) => {
    const { links, head } = await preload(locale)
    expect(head).toHaveBeenCalledTimes(1)
    expect(links).toEqual([{
      rel: 'preload', as: 'fetch', type: 'application/json', crossorigin: 'anonymous', fetchpriority: 'low',
      href: `/workspace/_i18n/${locale}hash/${locale}/messages.json`,
    }])
  })

  it('waits for the saved cookie preference and initial route locale detection', async () => {
    expect((await preload('en')).plugin.dependsOn).toEqual([
      'liwan-locale-preference', 'i18n:plugin:route-locale-detect',
    ])
  })

  it('uses the same CDN origin and base path as Nuxt i18n message delivery', async () => {
    const { links } = await preload('ar', { cdn: 'https://assets.example.test/static/', useCdn: true })
    expect(links[0].href).toBe('https://assets.example.test/static/workspace/_i18n/arhash/ar/messages.json')
  })

  it('keeps message delivery same-origin when CDN message delivery is disabled', async () => {
    const { links } = await preload('en', { cdn: 'https://assets.example.test/', useCdn: false })
    expect(links[0].href).toBe('/workspace/_i18n/enhash/en/messages.json')
  })

  it('normalizes route boundary slashes', async () => {
    const { links } = await preload('ar', { route: '///_i18n///' })
    expect(links[0].href).toBe('/_i18n/arhash/ar/messages.json')
  })

  it('does not guess a URL for an unavailable locale', async () => {
    const { head, links } = await preload('fr')
    expect(head).not.toHaveBeenCalled()
    expect(links).toEqual([])
  })
})
