import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CHANGE_REQUEST_MESSAGE_MAX, CHANGE_REQUEST_TOPICS } from '@liwan/commercial-contracts'
import * as subscriptionUtils from '../../utils/subscription'

// The request panel's own script runs with a mocked API and the Nuxt auto-imports stood in for; its template renders with plain stand-ins.
const filename = resolve(import.meta.dirname, '../subscription/requests/new.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
const transpile = (source: string) => ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
const stripImports = (source: string) => source.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
const script = stripImports(compileScript(descriptor, { id: 'subscription-request' }).content).replaceAll('import.meta.client', 'true').replace('export default', 'return')
const template = compileTemplate({ source: descriptor.template!.content, filename, id: 'subscription-request', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
const render = new Function('Vue', transpile(template.code))(Vue)

const LOCKED = [{ appId: 'crm', labelKey: 'nav.crm', icon: 'i-lucide-users' }, { appId: 'hr', labelKey: 'nav.hr', icon: 'i-lucide-users' }]
const apiError = (statusCode: number, code: string) => Object.assign(new Error(code), { statusCode, data: { code } })
const memoryStore = () => { const m = new Map<string, string>(); return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k), size: () => m.size } }

async function mountPanel(options: { capabilities?: string[]; rootCompany?: boolean; query?: Record<string, string>; canRequest?: boolean; requestChange?: ReturnType<typeof vi.fn>; store?: ReturnType<typeof memoryStore>; lang?: string } = {}) {
  const capabilities = options.capabilities ?? ['subscription.read', 'subscription.manage']
  const store = options.store ?? memoryStore()
  vi.stubGlobal('window', { sessionStorage: store })
  vi.stubGlobal('document', undefined)
  const api = {
    requestChange: options.requestChange ?? vi.fn(async () => ({ id: 'lead-1', status: 'new', created_at: '2026-12-19T00:00:00.000Z' })),
    done: vi.fn((action: string) => store.removeItem(`liwan:idem:${action}`)),
  }
  const navigateTo = vi.fn()
  const messages: Record<string, string> = {}
  const bindings = {
    ...subscriptionUtils, CHANGE_REQUEST_MESSAGE_MAX, CHANGE_REQUEST_TOPICS,
    focusFormField: vi.fn(), lockedApplications: () => LOCKED,
    _defineComponent: Vue.defineComponent, _withAsyncContext: (fn: () => unknown) => [fn(), () => {}],
    ref: Vue.ref, reactive: Vue.reactive, computed: Vue.computed, watch: Vue.watch, nextTick: Vue.nextTick, definePageMeta: () => {}, navigateTo,
    useI18n: () => ({ t: (key: string) => messages[key] ?? key, locale: Vue.ref(options.lang ?? 'ar') }),
    useRoute: () => ({ query: options.query ?? {} }), useHydrated: () => Vue.ref(true), useMe: () => ({ me: Vue.ref({ id: 1 }) }),
    useSubscriptionApi: () => api,
    useCustomerCapabilities: () => ({
      can: (capability: string) => capabilities.includes(capability), rootCompany: Vue.computed(() => options.rootCompany ?? true),
      // The page asks `canRequest`, which a read-only account keeps: it does not look at the write capabilities `can` answers for.
      canRequest: Vue.computed(() => options.canRequest ?? (capabilities.includes('subscription.manage') && (options.rootCompany ?? true))),
    }),
  }
  const component = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
  const scope = Vue.effectScope()
  const state = Vue.proxyRefs(await scope.run(() => component.setup({}, { expose: () => {} })))
  const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => Object.fromEntries(Object.entries(Vue.toRaw(state)).filter(([key]) => !key.startsWith('$'))), render }))
  for (const name of new Set([...descriptor.template!.content.matchAll(/<([A-Z]\w*)/g)].map(match => match[1]!))) {
    app.component(name, Vue.defineComponent({
      name, inheritAttrs: false,
      setup(_, { attrs, slots }) {
        return () => Vue.h('div', { 'data-component': name, 'data-testid': attrs['data-testid'] as string | undefined, 'data-dirty': attrs.dirty === undefined ? undefined : String(attrs.dirty), 'data-to': attrs.to as string | undefined },
          [[attrs.title, attrs.label, attrs.description, attrs.error].filter(Boolean).join(' '), slots.default?.(), slots.footer?.()])
      },
    }))
  }
  const html = async () => renderToString(app)
  return { state, api, navigateTo, store, html, stop: () => scope.stop() }
}
const fill = (state: Record<string, any>, values: { topics?: string[]; message?: string; users?: number | null; appIds?: string[] }) => {
  if (values.topics) state.form.topics = values.topics
  if (values.message !== undefined) state.form.message = values.message
  if (values.users !== undefined) state.form.users = values.users
  if (values.appIds) state.form.appIds = values.appIds
}
afterEach(() => vi.unstubAllGlobals())

describe('the change request panel', () => {
  it('opens with the topic or the application the link chose', async () => {
    const byApp = await mountPanel({ query: { app: 'crm' } })
    expect(byApp.state.form.topics).toEqual(['apps']); expect(byApp.state.form.appIds).toEqual(['crm'])
    const byTopic = await mountPanel({ query: { topic: 'storage' } })
    expect(byTopic.state.form.topics).toEqual(['storage'])
    const none = await mountPanel({ query: { topic: 'prices', app: 'NOT-an-id' } })
    expect(none.state.form.topics).toEqual([]); expect(none.state.form.appIds).toEqual([])
  })

  it('shows the form with the request wording and no price, over the subscription page', async () => {
    const { html } = await mountPanel()
    const page = await html()
    expect(page).toContain('data-testid="change-request-form"'); expect(page).toContain('subscription.request.title'); expect(page).toContain('data-testid="request-next"'); expect(page).toContain('subscription.request.next'); expect(page).toContain('data-component="SubscriptionOverview"')
    expect(page).toContain('data-testid="request-send"'); expect(page).not.toMatch(/SAR|ر\.س|quote|preview/i)
  })

  it('tells a reader who may not manage the subscription who to ask, with no form', async () => {
    const page = await (await mountPanel({ capabilities: ['subscription.read'] })).html()
    expect(page).toContain('subscription.request.askManager'); expect(page).not.toContain('change-request-form')
  })

  it('names the root company to a branch session instead of a form', async () => {
    const page = await (await mountPanel({ capabilities: ['subscription.read'], rootCompany: false })).html()
    expect(page).toContain('data-testid="request-root-company-required"'); expect(page).not.toContain('change-request-form')
  })

  it('shows the form and sends for a read-only account: the request is its way back to sales', async () => {
    // A read-only account (trial ended, unpaid, cancelled) holds no write capability, yet `canRequest` stays for the root company's manager.
    const { state, html, api } = await mountPanel({ capabilities: ['subscription.read'], canRequest: true })
    expect(await html()).toContain('change-request-form')
    fill(state, { topics: ['other'], message: 'We want to come back' })
    await state.submit()
    expect(api.requestChange).toHaveBeenCalledOnce()
  })

  it('refuses an empty request before anything is sent, and names the fields', async () => {
    const { state, api } = await mountPanel()
    await state.submit()
    expect(api.requestChange).not.toHaveBeenCalled()
    expect(state.invalid).toEqual(['topics', 'message'])
    fill(state, { topics: ['users'], message: 'x', users: 0 })
    await Vue.nextTick()
    await state.submit()
    expect(api.requestChange).not.toHaveBeenCalled(); expect(state.invalid).toEqual(['users'])
  })

  it('sends the topics, the numbers of the ticked topics only, the language and a key, then returns to the overview with the confirmation', async () => {
    const { state, api, navigateTo } = await mountPanel({ lang: 'en' })
    fill(state, { topics: ['apps', 'users'], message: '  We need CRM  ', users: 12, appIds: ['crm', 'unknown'] })
    state.form.storageGb = 500
    await state.submit()
    expect(api.requestChange).toHaveBeenCalledOnce()
    expect(api.requestChange.mock.calls[0]![0]).toEqual({
      idempotency_key: expect.stringMatching(/^[0-9a-f-]{36}$/), topics: ['apps', 'users'], message: 'We need CRM', lang: 'en', requested: { app_ids: ['crm'], users: 12 },
    })
    expect(navigateTo).toHaveBeenCalledWith({ path: '/subscription', query: { request: 'sent' } }, { replace: true })
    expect(state.dirty).toBe(false)
  })

  it('replays the same key when the same content is sent again after a failure, and a new key for changed content', async () => {
    const requestChange = vi.fn().mockRejectedValueOnce(apiError(503, 'commercial_unavailable')).mockRejectedValueOnce(apiError(503, 'commercial_unavailable')).mockResolvedValue({ id: 'l', status: 'new', created_at: '' })
    const { state, store } = await mountPanel({ requestChange })
    fill(state, { topics: ['other'], message: 'first' })
    await state.submit(); await state.submit()
    const sameKey = requestChange.mock.calls.map(call => call[0].idempotency_key)
    expect(sameKey[0]).toBe(sameKey[1])
    expect(store.size()).toBe(1)
    fill(state, { message: 'changed' })
    await state.submit()
    expect(requestChange.mock.calls[2]![0].idempotency_key).not.toBe(sameKey[0])
  })

  it.each([
    [429, 'too_many_requests', 'subscription.request.errors.tooMany'],
    [429, 'rate_limited', 'subscription.request.errors.tooMany'],
    [409, 'admin_login_required', 'subscription.request.errors.adminLoginRequired'],
    [409, 'tenant_retiring', 'subscription.request.errors.retiring'],
    [403, 'forbidden', 'subscription.request.errors.forbidden'],
    [403, 'root_company_required', 'subscription.change.rootCompanyRequired'],
    [422, 'invalid', 'subscription.request.errors.invalid'],
    [503, 'commercial_unavailable', 'subscription.request.errors.failed'],
  ])('words a %s %s refusal and keeps what was typed', async (status, code, key) => {
    const { state, html, navigateTo } = await mountPanel({ requestChange: vi.fn().mockRejectedValue(apiError(status, code)) })
    fill(state, { topics: ['other'], message: 'keep me' })
    await state.submit()
    expect(state.refusal).toBe(key)
    expect(await html()).toContain(key)
    expect(state.form.message).toBe('keep me'); expect(navigateTo).not.toHaveBeenCalled(); expect(state.dirty).toBe(true)
  })

  it('protects the draft: dirty once something is typed, clean again when nothing differs from the link', async () => {
    const { state, html } = await mountPanel({ query: { topic: 'users' } })
    expect(state.dirty).toBe(false)
    fill(state, { message: 'draft' })
    expect(state.dirty).toBe(true)
    expect(await html()).toContain('data-dirty="true"')
  })

  it('lets a lost answer to an edited body start a new request instead of reusing the refused key', async () => {
    const requestChange = vi.fn().mockRejectedValueOnce(apiError(409, 'idempotency_conflict')).mockResolvedValue({ id: 'l', status: 'new', created_at: '' })
    const { state, api } = await mountPanel({ requestChange })
    fill(state, { topics: ['other'], message: 'one' })
    await state.submit()
    expect(api.done).toHaveBeenCalledOnce()
    await state.submit()
    expect(requestChange.mock.calls[1]![0].idempotency_key).not.toBe(requestChange.mock.calls[0]![0].idempotency_key)
  })

  it('caps the message at the contract length', () => {
    expect(readFileSync(filename, 'utf8')).toContain(':maxlength="CHANGE_REQUEST_MESSAGE_MAX"')
    expect(CHANGE_REQUEST_MESSAGE_MAX).toBe(1000)
  })
})
