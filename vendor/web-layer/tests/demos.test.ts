import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { compileScript, parse } from 'vue/compiler-sfc'
import { renderToString } from 'vue/server-renderer'
import ts from 'typescript'
import type { PlatformDemoAction } from '@liwan/commercial-contracts/platform'
import type { PlatformDemo } from '@liwan/commercial-contracts/platform/read'
import * as demoContracts from '@liwan/commercial-contracts/platform/read'
import * as demos from '../app/components/platform-center/workspaces/demos'
import * as workspaceHelpers from '../app/components/platform-center/workspaces/workspaces'

const messages = (locale: 'ar' | 'en') => JSON.parse(readFileSync(join(__dirname, `../i18n/locales/${locale}/platformCenterWorkspaces.json`), 'utf8')).platformCenterWorkspaces
const at = (tree: unknown, key: string) => key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], tree)

const demo: PlatformDemo = {
  slug: 'demo-0123456789ab', state: 'active', created_at: '2026-12-28T10:00:00.000Z',
  expires_at: '2026-12-29T10:00:00.000Z', extended_count: 0, lead_id: 42,
}
const now = () => Date.parse('2026-12-28T12:00:00.000Z')
const ACTOR = '42:1'

describe('demo row helpers', () => {
  it('links the CRM lead only for a reader who may see it', () => {
    expect(demos.demoLeadTo(42, true)).toBe('/crm/opportunities/42')
    expect(demos.demoLeadTo(null, true)).toBeNull()
    expect(demos.demoLeadTo(42, false)).toBeNull()
  })

  it('offers each action only for the states the control plane acts on', () => {
    expect(demos.demoActionAvailable({ ...demo, state: 'provisioning' }, 'extend', now())).toBe(false)
    expect(demos.demoActionAvailable(demo, 'extend', Date.parse(demo.expires_at))).toBe(false)
    expect(demos.demoActionAvailable({ ...demo, state: 'provisioning' }, 'drop', now())).toBe(true)
    expect(demos.demoActionAvailable({ ...demo, state: 'dropped' }, 'drop', now())).toBe(false)
    expect(demos.demoActionAvailable({ ...demo, state: 'dropped' }, 'cooldown', now())).toBe(true)
    expect(demos.demoActionAvailable(demo, 'cooldown', now())).toBe(false)
  })

  it('counts the minutes left of a running demo and never goes below zero', () => {
    expect(demos.demoRemainingMinutes(demo, now())).toBe(1320)
    expect(demos.demoRemainingMinutes(demo, Date.parse('2026-12-30T00:00:00Z'))).toBe(0)
    expect(demos.demoRemainingMinutes({ ...demo, state: 'dropped' }, now())).toBeNull()
  })
})

describe('demo actions', () => {
  function actions(clock: () => number = now) {
    const items = Vue.ref([demo])
    const page = Vue.ref(1)
    const actor = Vue.ref<string | null>(ACTOR)
    // Like the list read, which swaps its rows on a page change before the composable's own page watcher runs.
    Vue.watch(page, () => { items.value = [] }, { flush: 'sync' })
    const send = vi.fn(async (..._args: unknown[]): Promise<PlatformDemoAction> => ({ slug: demo.slug, outcome: 'extended', expires_at: demo.expires_at }))
    const refresh = vi.fn(async () => {})
    const model = demos.useDemoActions({ items, page, actor, hydrated: Vue.ref(true), send, refresh, now: clock })
    return { items, page, actor, send, refresh, model }
  }

  it('sends nothing for a reader who may not act', async () => {
    const { model, actor, send } = actions()
    actor.value = null
    model.open(demo, 'extend')
    expect(model.selection.value).toBeNull()
    await model.submit()
    expect(send).not.toHaveBeenCalled()
  })

  it.each([null, '43:1', '42:2'])('drops an open confirmation when the actor becomes %s', async next => {
    const { model, actor, send } = actions()
    model.open(demo, 'drop')
    model.reason.value = 'Visitor has finished'
    model.confirmSlug.value = demo.slug
    actor.value = next
    expect(model.selection.value).toBeNull()
    expect(model.reason.value).toBe('')
    await model.submit()
    expect(send).not.toHaveBeenCalled()
  })

  it('does not carry a failed confirmation over to another actor', async () => {
    const { model, actor, send } = actions()
    let reject!: (cause: unknown) => void
    send.mockImplementationOnce(() => new Promise((_done, fail) => { reject = fail }))
    model.open(demo, 'extend')
    model.reason.value = 'More time requested'
    const pending = model.submit()
    actor.value = '43:1'
    reject({ statusCode: 503 })
    await pending
    expect(model.selection.value).toBeNull()
    expect(model.failureKey.value).toBeUndefined()
    expect(model.busy.value).toBe(false)
  })

  it('rechecks the expiry at submission even when the row did not change', async () => {
    let instant = now()
    const { model, send, refresh } = actions(() => instant)
    model.open(demo, 'extend')
    model.reason.value = 'More time requested'
    instant = Date.parse('2026-12-30T00:00:00Z')
    await model.submit()
    expect(send).not.toHaveBeenCalled()
    expect(model.selection.value).toBeNull()
    expect(refresh).toHaveBeenCalledOnce()
  })

  it('requires the exact slug and a reason before a destructive action', async () => {
    const { model, send } = actions()
    model.open(demo, 'drop')
    model.confirmSlug.value = demo.slug
    await model.submit()
    model.reason.value = 'Visitor has finished'
    model.confirmSlug.value = 'demo-ffffffffffff'
    await model.submit()
    expect(send).not.toHaveBeenCalled()
    model.confirmSlug.value = demo.slug
    await model.submit()
    expect(send).toHaveBeenCalledWith(demo.slug, 'drop', { confirm_slug: demo.slug, clear_cooldown: false, reason: 'Visitor has finished' })
  })

  it.each([
    ['another slug', { slug: 'demo-ffffffffffff' }], ['a new expiry', { expires_at: '2026-12-29T11:00:00.000Z' }], ['a new state', { state: 'dropping' as const }],
    ['another extension count', { extended_count: 1 }], ['another lead', { lead_id: 43 }],
  ])('refuses a confirmation whose row now has %s', async (_name, change) => {
    const { model, items, send, refresh } = actions()
    model.open(demo, 'drop')
    model.reason.value = 'Visitor has finished'
    model.confirmSlug.value = demo.slug
    items.value = [{ ...demo, ...change }]
    await model.submit()
    expect(send).not.toHaveBeenCalled()
    expect(model.selection.value).toBeNull()
    expect(model.failureKey.value).toBe('platformCenterWorkspaces.demos.errors.conflict')
    expect(refresh).toHaveBeenCalledOnce()
  })

  it('clears a waiting period only for a row that is still removed', async () => {
    const { model, items, send } = actions()
    items.value = [{ ...demo, state: 'dropped' }]
    model.open(items.value[0]!, 'cooldown')
    model.reason.value = 'Allow a new demo'
    model.confirmSlug.value = demo.slug
    items.value = [demo]
    await model.submit()
    expect(send).not.toHaveBeenCalled()
    await vi.waitFor(() => expect(model.busy.value).toBe(false))
    items.value = [{ ...demo, state: 'dropped' }]
    model.open(items.value[0]!, 'cooldown')
    model.reason.value = 'Allow a new demo'
    model.confirmSlug.value = demo.slug
    await model.submit()
    expect(send).toHaveBeenCalledWith(demo.slug, 'drop', { confirm_slug: demo.slug, clear_cooldown: true, reason: 'Allow a new demo' })
  })

  it('posts the observed expiry once, blocks a second submission and refreshes after success', async () => {
    const { model, send, refresh } = actions()
    let resolve!: (value: PlatformDemoAction) => void
    send.mockImplementationOnce(() => new Promise(done => { resolve = done }))
    model.open(demo, 'extend')
    model.reason.value = 'Time for another session'
    model.hours.value = 3
    const pending = model.submit()
    await model.submit()
    expect(send).toHaveBeenCalledOnce()
    expect(send).toHaveBeenCalledWith(demo.slug, 'extend', { hours: 3, expected_expires_at: demo.expires_at, reason: 'Time for another session' })
    resolve({ slug: demo.slug, outcome: 'extended', expires_at: demo.expires_at })
    await pending
    expect(refresh).toHaveBeenCalledOnce()
    expect(model.selection.value).toBeNull()
    expect(model.outcome.value).toBe('extended')
  })

  it.each(['demo_expiry_changed', 'demo_not_active'])('refreshes after a %s refusal and asks for a new confirmation', async code => {
    const { model, send, refresh } = actions()
    send.mockRejectedValueOnce({ statusCode: 409, data: { data: { code } } })
    model.open(demo, 'extend')
    model.reason.value = 'More time requested'
    await model.submit()
    expect(refresh).toHaveBeenCalledOnce()
    expect(model.selection.value).toBeNull()
    expect(model.failureKey.value).toBe('platformCenterWorkspaces.demos.errors.conflict')
  })

  it('keeps a refused action and a failed refresh visible', async () => {
    const { model, send, refresh } = actions()
    send.mockRejectedValueOnce({ statusCode: 403, data: { data: { code: 'forbidden' } } })
    model.open(demo, 'extend')
    model.reason.value = 'More time requested'
    await model.submit()
    expect(model.failureKey.value).toBe('platformCenter.errors.forbidden')
    send.mockRejectedValueOnce({ statusCode: 409 })
    refresh.mockRejectedValueOnce(new Error('Network unavailable'))
    await expect(model.submit()).resolves.toBeUndefined()
    expect(model.failureKey.value).toBe('platformCenter.errors.generic')
  })

  const deferred = <T>() => {
    let resolve!: (value: T) => void
    let reject!: (cause: unknown) => void
    const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail })
    return { promise, resolve, reject }
  }
  const success: PlatformDemoAction = { slug: demo.slug, outcome: 'extended', expires_at: demo.expires_at }
  function confirm(model: ReturnType<typeof actions>['model']) {
    model.open(demo, 'extend')
    model.reason.value = 'More time requested'
  }

  it('discards the confirmation quietly when the demo page changes', () => {
    const { model, page, refresh } = actions()
    confirm(model)
    page.value = 2
    expect(model.selection.value).toBeNull()
    expect(model.reason.value).toBe('')
    expect(model.failureKey.value).toBeUndefined()
    expect(refresh).not.toHaveBeenCalled()
  })

  it('still tells the same actor the result after a page change during the call', async () => {
    const { model, page, send } = actions()
    const call = deferred<PlatformDemoAction>()
    send.mockReturnValueOnce(call.promise)
    confirm(model)
    const pending = model.submit()
    page.value = 2
    call.resolve(success)
    await pending
    expect(model.outcome.value).toBe('extended')
    expect(model.busy.value).toBe(false)
  })

  it.each(['success', 'conflict', 'changed row'])('stays busy through the refresh after a %s', async path => {
    const { model, items, send, refresh } = actions()
    const reload = deferred<void>()
    refresh.mockReturnValueOnce(reload.promise)
    if (path === 'conflict') send.mockRejectedValueOnce({ statusCode: 409 })
    confirm(model)
    if (path === 'changed row') items.value = [{ ...demo, extended_count: 1 }]
    const pending = path === 'changed row' ? undefined : model.submit()
    await vi.waitFor(() => expect(refresh).toHaveBeenCalledOnce())
    expect(model.busy.value).toBe(true)
    model.open(demo, 'drop')
    expect(model.selection.value).toBeNull()
    reload.resolve()
    await pending
    await vi.waitFor(() => expect(model.busy.value).toBe(false))
    model.open(demo, 'drop')
    expect(model.selection.value).not.toBeNull()
  })

  it.each(['success', 'conflict'])('tells a changed actor nothing of a late %s and lets them act', async answer => {
    const { model, actor, send, refresh } = actions()
    const call = deferred<PlatformDemoAction>()
    send.mockReturnValueOnce(call.promise)
    confirm(model)
    const pending = model.submit()
    actor.value = '43:1'
    if (answer === 'success') call.resolve(success)
    else call.reject({ statusCode: 409 })
    await pending
    expect(model.outcome.value).toBeUndefined()
    expect(model.failureKey.value).toBeUndefined()
    expect(refresh).not.toHaveBeenCalled()
    confirm(model)
    await model.submit()
    expect(model.outcome.value).toBe('extended')
  })

  it.each(['success', 'conflict'])('hides a late refresh error after a %s from a changed actor', async answer => {
    const { model, actor, send, refresh } = actions()
    const reload = deferred<void>()
    refresh.mockReturnValueOnce(reload.promise)
    if (answer === 'conflict') send.mockRejectedValueOnce({ statusCode: 409 })
    confirm(model)
    const pending = model.submit()
    await vi.waitFor(() => expect(refresh).toHaveBeenCalledOnce())
    actor.value = '43:1'
    reload.reject(new Error('Network unavailable'))
    await pending
    expect(model.failureKey.value).toBeUndefined()
    expect(model.outcome.value).toBeUndefined()
    expect(model.busy.value).toBe(false)
  })

  it.each([['cooldown', 'cooldown_already_clear'], ['drop', 'already_ended']] as const)('words an already_ended answer to %s as %s', async (mode, expected) => {
    const { model, items, send } = actions()
    items.value = [{ ...demo, state: mode === 'cooldown' ? 'dropped' : 'active' }]
    send.mockResolvedValueOnce({ ...success, outcome: 'already_ended' })
    model.open(items.value[0]!, mode)
    model.reason.value = 'Visitor has finished'
    model.confirmSlug.value = demo.slug
    await model.submit()
    expect(model.outcome.value).toBe(expected)
  })

  it.each(['ar', 'en'] as const)('has %s words for capacity, actions, outcomes and errors', locale => {
    const tree = messages(locale)
    const keys = ['empty', 'capacity', 'disabled', 'remaining', 'ended', 'extend', 'drop', 'cooldown', 'reason', 'hours', 'confirmSlug', 'errors.conflict',
      ...['extend', 'drop', 'cooldown'].flatMap(mode => [`confirm.${mode}`, `hints.${mode}`]),
      ...['extended', 'dropped', 'cooldown_cleared', 'cooldown_already_clear', 'already_ended'].map(outcome => `outcomes.${outcome}`)]
    for (const key of keys) expect(at(tree, `demos.${key}`), `${locale}: ${key}`).toEqual(expect.any(String))
  })
})

type SameDraft = (to: { query: Record<string, string> }, from: { query: Record<string, string> }) => boolean
type RenderOptions = { manage?: boolean; crm?: boolean; readOnly?: boolean; tenantReadOnly?: boolean; leadId?: number | null; page?: number; capacity?: { used: number; limit: number | null } }

/** Compiles and renders the real demo component; only the network, session and shared UI boundaries are substituted. */
async function renderDemos(locale: 'ar' | 'en', options: RenderOptions = {}) {
  const filename = join(__dirname, '../app/components/platform-center/workspaces/WorkspaceDemos.vue')
  const { descriptor } = parse(readFileSync(filename, 'utf8'), { filename })
  const { content } = compileScript(descriptor, { id: 'demos', inlineTemplate: true })
  const js = ts.transpileModule(content, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true } }).outputText
  const tree = messages(locale)
  const t = (key: string, params: Record<string, unknown> = {}) => {
    const message = at(tree, key.replace('platformCenterWorkspaces.', ''))
    return typeof message === 'string' ? message.replace(/\{(\w+)\}/g, (_match, name) => String(params[name] ?? '')) : key
  }
  for (const [key, value] of Object.entries({ ref: Vue.ref, computed: Vue.computed, onMounted: Vue.onMounted, onUnmounted: Vue.onUnmounted })) vi.stubGlobal(key, value)
  vi.stubGlobal('useI18n', () => ({ t }))
  vi.stubGlobal('useRoute', () => ({ query: { demoPage: String(options.page ?? 1), q: 'preserved' } }))
  vi.stubGlobal('useRouter', () => ({ replace: vi.fn() }))
  vi.stubGlobal('useHydrated', () => Vue.ref(true))
  vi.stubGlobal('listPageNumber', (value: string | undefined) => Number(value ?? 1))
  vi.stubGlobal('useAccess', () => ({ can: (key: string) => key === 'crm.leads.read' ? options.crm === true : key === 'platform_center.operations.manage' && options.manage === true }))
  vi.stubGlobal('useMe', () => ({ me: Vue.ref({ id: 42, company: { id: 1 }, read_only: options.readOnly ?? false, platform: { read_only: options.tenantReadOnly ?? false } }) }))
  const requested: unknown[] = []
  const api = {
    usePlatformCenterApi: (path: string, _schema: unknown, query: { query: () => unknown }) => {
      requested.push([path, query.query()])
      const row = { ...demo, expires_at: '2099-12-29T10:00:00.000Z', lead_id: options.leadId === undefined ? 42 : options.leadId }
      return { data: Vue.ref({ items: [row], total: 51, capacity: options.capacity ?? { used: 9, limit: 10 } }), error: Vue.ref(null), status: Vue.ref('success'), refresh: async () => {} }
    },
    usePlatformCenterDemoAction: () => async () => ({ slug: demo.slug, outcome: 'extended', expires_at: demo.expires_at }),
  }
  const modules: Record<string, unknown> = { read: demoContracts, calendarDate: { formatLiwanDateTime: (value: string) => value }, usePlatformCenterApi: api, workspaces: workspaceHelpers, demos }
  const exports: { default?: Vue.Component } = {}
  new Function('require', 'exports', js)((id: string) => id === 'vue' ? Vue : modules[id.split('/').at(-1)!] ?? {}, exports)
  const app = Vue.createSSRApp({ render: () => Vue.h('div', { dir: locale === 'ar' ? 'rtl' : 'ltr' }, [Vue.h(exports.default!)]) })
  const slot = { setup: (_: unknown, { slots }: Vue.SetupContext) => () => Vue.h('div', slots.default?.()) }
  let sameDraft: SameDraft | undefined
  app.component('SharedUnsavedChanges', { props: ['sameDraft'], setup: props => { sameDraft = props.sameDraft as SameDraft; return () => null } })
  for (const name of ['SharedRecordSection', 'SharedPageState', 'SharedInlineConfirm', 'UAlert', 'UFormField', 'UTextarea', 'UInput']) app.component(name, slot)
  app.component('UButton', { setup: (_: unknown, { slots }: Vue.SetupContext) => () => Vue.h('button', slots.default?.()) })
  app.component('SharedPagination', { props: ['page', 'pages'], setup: props => () => Vue.h('nav', { 'data-page': props.page, 'data-pages': props.pages }) })
  app.component('SharedStatusBadge', { props: ['label'], setup: props => () => Vue.h('span', props.label) })
  app.component('NuxtLink', { props: ['to'], setup: (props, { slots }) => () => Vue.h('a', { href: props.to }, slots.default?.()) })
  const html = await renderToString(app)
  return { html, requested, sameDraft: sameDraft! }
}

describe('the demo screen', () => {
  afterEach(() => vi.unstubAllGlobals())

  it.each(['ar', 'en'] as const)('renders capacity, status, pagination, actions and the permitted CRM link in %s', async locale => {
    const { html, requested } = await renderDemos(locale, { crm: true, manage: true, page: 2 })
    expect(requested).toEqual([['/demos', { page: 2 }]])
    expect(html).toContain(locale === 'ar' ? 'السعة المستخدمة: 9 من 10' : 'Capacity in use: 9 of 10')
    expect(html).toContain(locale === 'ar' ? 'نشطة' : 'Active')
    expect(html).toContain('href="/crm/opportunities/42"')
    expect(html).toContain('data-page="2"')
    expect(html).toContain('data-pages="3"')
    expect(html).toContain(locale === 'ar' ? 'تمديد التجربة' : 'Extend demo')
    expect(html).toContain(locale === 'ar' ? 'إنهاء التجربة' : 'End demo')
    expect(html).not.toContain('platformCenterWorkspaces.demos.')
  })

  it.each([{ manage: false }, { manage: true, readOnly: true }, { manage: true, tenantReadOnly: true }])('has no write actions for %j', async options => {
    expect((await renderDemos('en', options)).html).not.toContain('<button')
  })

  it.each([{ crm: false }, { crm: true, leadId: null }])('hides the CRM link for %j', async options => {
    expect((await renderDemos('en', options)).html).not.toContain('href="/crm/')
  })

  it('abandons the draft only for another demo page', async () => {
    const { sameDraft } = await renderDemos('en', { manage: true })
    expect(sameDraft({ query: { demoPage: '2', q: 'a' } }, { query: { demoPage: '2', q: 'b' } })).toBe(true)
    expect(sameDraft({ query: { demoPage: '2' } }, { query: {} })).toBe(false)
  })

  it('says new demos are disabled and counts the slots of all pages', async () => {
    const { html } = await renderDemos('en', { capacity: { used: 11, limit: null } })
    expect(html).toContain('New demos are disabled. Capacity in use: 11')
  })
})
