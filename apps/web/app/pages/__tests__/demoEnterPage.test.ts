import { resolve } from 'node:path'
import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import * as loginFlow from '../../components/auth/loginFlow'

const TOKEN = 'k3Jd9fLq0aZxCvBnMqWeRtYuIoPaSdFgHjKl1234567'
const SITE = 'https://site.example/demo'
const apps: Array<() => void> = []
afterEach(() => { apps.splice(0).forEach(stop => stop()); vi.unstubAllGlobals() })

const dump = (node: HostNode): string => [node.type, node.text ?? '', JSON.stringify(node.props), ...node.children.map(dump)].join(' ')
const settle = async () => { await new Promise(done => setTimeout(done, 0)); await Vue.nextTick() }
const pass = (tag: string) => Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h(tag, slots.default?.()) })

async function open(hash: string, fetch: (url: string, options: unknown) => Promise<unknown>, siteUrl: string | null = SITE) {
  const location = { hash, pathname: '/demo/enter', search: '', assign: vi.fn() }
  const history = { state: { back: null, current: `/demo/enter${hash}` }, replaceState: vi.fn(() => { location.hash = '' }) }
  const router = { replace: vi.fn(async () => {}) }
  const $fetch = vi.fn(fetch)
  vi.stubGlobal('window', { location, history })
  vi.stubGlobal('$fetch', $fetch)
  const Page = loadShared(resolve(import.meta.dirname, '../demo/enter.vue'), {
    modules: { '~/components/auth/loginFlow': loginFlow, '@/composables/useDemoSiteUrls': { useDemoSiteUrls: () => Vue.ref({ siteUrl, expiredUrl: null }) } },
    globals: { definePageMeta: () => {}, useHead: () => {}, useRouter: () => router },
  })
  const app = hostRenderer.createApp(Page)
  for (const [tag, component] of Object.entries({ ...DEFAULT_STUBS, SharedStandalonePage: pass('main'), SharedSaduLoader: pass('loader') })) app.component(tag, component)
  const root = createHostNode()
  app.mount(root)
  apps.push(() => app.unmount())
  await settle()
  return { location, history, router, $fetch, html: () => dump(root) }
}

describe('/demo/enter', () => {
  it('takes the token out of the address before the request, then loads the workspace from scratch', async () => {
    const hashAtRequest: string[] = []
    const view = await open(`#token=${TOKEN}`, async () => { hashAtRequest.push(window.location.hash); return { ok: true } })
    expect(view.history.replaceState).toHaveBeenCalledWith({ back: null, current: '/demo/enter' }, '', '/demo/enter')
    expect(view.history.replaceState.mock.invocationCallOrder[0]!).toBeLessThan(view.$fetch.mock.invocationCallOrder[0]!)
    expect(view.router.replace).toHaveBeenCalledWith('/demo/enter')
    expect(hashAtRequest).toEqual([''])
    expect(view.$fetch).toHaveBeenCalledWith('/api/commercial/demo/enter', { method: 'POST', body: { token: TOKEN }, retry: 0 })
    expect(view.location.assign).toHaveBeenCalledWith('/')
    expect(view.html()).not.toContain(TOKEN)
  })

  it.each([
    [400, 'invalid_handoff', 'demo.enter.failed'],
    [403, 'demo_expired', 'auth.demoExpired'],
    [503, 'unavailable', 'demo.enter.unavailable'],
    [404, undefined, 'demo.enter.unavailable'],
  ])('explains a %s %s and offers the site demo page, without showing the token', async (statusCode, code, message) => {
    const view = await open(`#token=${TOKEN}`, async () => { throw { statusCode, data: { statusCode, data: { code } } } })
    expect(view.html()).toContain(message)
    expect(view.html()).toContain(SITE)
    expect(view.html()).not.toContain(TOKEN)
    expect(view.location.assign).not.toHaveBeenCalled()
  })

  it('refuses a link with no token without asking the server, and offers no link when none is configured', async () => {
    const view = await open('', async () => ({ ok: true }), null)
    expect(view.$fetch).not.toHaveBeenCalled()
    expect(view.html()).toContain('demo.enter.failed')
    expect(view.html()).not.toContain('demo.siteLink')
  })
})
