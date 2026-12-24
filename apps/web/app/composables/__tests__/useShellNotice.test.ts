import { afterEach, describe, expect, it, vi } from 'vitest'
import { createSSRApp, effectScope, ref, type EffectScope } from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { createError } from 'h3'
import { useRefreshShellNotice, useShellNotice } from '../useShellNotice'
import { clearSessionEnd, onSessionEnd } from '../../utils/tenantSuspension'

const scopes: EffectScope[] = [], clients: QueryClient[] = []
afterEach(() => {
  scopes.splice(0).forEach(scope => scope.stop()); clients.splice(0).forEach(client => client.clear()); vi.useRealTimers(); vi.unstubAllGlobals()
  clearSessionEnd(); onSessionEnd(() => {})
})

const view = (over: Record<string, unknown> = {}) => ({ state: 'trialing', trial_ends_at: new Date(Date.now() + 2 * 86_400_000).toISOString(), grace_ends_at: null, cancellation: null, pending_free_base_lock: null, ...over })
async function mount(meOver: Record<string, unknown>, subscription = vi.fn(async () => view()), options: { path?: string, refresh?: () => Promise<unknown> } = {}) {
  const me = ref<Record<string, unknown> | null>({ id: 1, company: { id: 2 }, capabilities: [], read_only: false, is_root_company: true, platform: { state: 'active' }, commercial: { mode: 'saas' }, ...meOver })
  const refreshMe = vi.fn(options.refresh ?? (async () => {}))
  const error = ref<unknown>()
  vi.stubGlobal('useMe', () => ({ me: { get value() { return me.value } }, error, refresh: refreshMe }))
  vi.stubGlobal('useRoute', () => ({ path: options.path ?? '/' }))
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useSubscriptionApi', () => ({ subscription }))
  const qc = new QueryClient(), scope = effectScope(), app = createSSRApp({ render: () => null })
  clients.push(qc); scopes.push(scope); app.use(VueQueryPlugin, { queryClient: qc })
  const api = app.runWithContext(() => scope.run(() => ({ ...useShellNotice(), refresh: useRefreshShellNotice() }))!)
  await new Promise(resolve => setTimeout(resolve, 20))
  return { subscription, me, error, refreshMe, ...api }
}

it('never requests the subscription for a plain member', async () => {
  const run = await mount({ capabilities: ['crm.leads.read'] })
  expect(run.subscription).not.toHaveBeenCalled()
  expect(run.notice.value).toBeNull()
})

it('still tells a member about the tenant payment lock, without asking for billing data', async () => {
  const run = await mount({ capabilities: [], platform: { state: 'payment_suspended' } })
  expect(run.subscription).not.toHaveBeenCalled()
  expect(run.notice.value).toMatchObject({ key: 'payment_suspended' })
  expect(run.notice.value?.action).toBeUndefined()
})

it('returns nothing and requests nothing in non_saas', async () => {
  const run = await mount({ capabilities: ['settings.branding.manage'], commercial: { mode: 'non_saas' }, platform: { state: 'payment_suspended' } })
  expect(run.subscription).not.toHaveBeenCalled()
  expect(run.notice.value).toBeNull()
})

it('reads the subscription once for a manager and shows the trial notice', async () => {
  const run = await mount({ capabilities: ['settings.branding.manage'] })
  expect(run.subscription).toHaveBeenCalledTimes(1)
  expect(run.notice.value).toMatchObject({ key: 'trial_ending', action: { to: '/subscription/change' } })
})

it('treats a missing subscription (404) as no notice', async () => {
  const run = await mount({ capabilities: ['settings.branding.manage'] }, vi.fn(async () => { throw { statusCode: 404 } }))
  expect(run.notice.value).toBeNull()
})

it('re-reads the subscription when a page reports a change, so a confirmed and a withdrawn deletion show at once', async () => {
  const due = new Date(Date.now() + 90 * 86_400_000).toISOString()
  const states = [view({ state: 'active' }), view({ state: 'active', deletion: { state: 'confirmed', due_at: due, hold_until: null } }), view({ state: 'active' })]
  const subscription = vi.fn(async () => states[Math.min(subscription.mock.calls.length - 1, states.length - 1)]!)
  const run = await mount({ capabilities: ['settings.branding.manage'] }, subscription)
  expect(run.notice.value).toBeNull()
  await run.refresh()
  expect(run.notice.value).toMatchObject({ key: 'workspace_deletion', level: 'scheduled' })
  await run.refresh()
  expect(run.notice.value).toBeNull()
  expect(subscription).toHaveBeenCalledTimes(3)
})

it.each([true, false])('tells vendor support about the trial with no step to buy (root company: %s)', async (is_root_company) => {
  const run = await mount({ role: 'vendor', capabilities: ['settings.branding.manage', 'access.roles.manage'], is_root_company })
  expect(run.subscription).toHaveBeenCalledTimes(1)
  expect(run.notice.value).toMatchObject({ key: 'trial_ending', messageKey: 'subscription.notice.support.trialEnding', action: { to: '/subscription' } })
})

describe('the demo countdown', () => {
  const MINUTE = 60_000
  const platform = (minutes: number, over: Record<string, unknown> = {}) => ({
    state: 'active', is_demo: true, demo_expires_at: new Date(Date.now() + minutes * MINUTE).toISOString(), readable_features: [], writable_features: [], ...over,
  })
  // Only the clock and the interval are faked: the mount waits on a real timeout.
  const fakeClock = () => vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })

  it('shows the time left, redraws it on the tick and asks for no subscription', async () => {
    fakeClock()
    const run = await mount({ capabilities: ['settings.branding.manage'], platform: platform(3 * 60) })
    expect(run.notice.value).toMatchObject({ key: 'demo_active', severity: 'info', params: { time: '03:00' } })
    await vi.advanceTimersByTimeAsync(2 * MINUTE)
    expect(run.notice.value).toMatchObject({ params: { time: '02:58' } })
    expect(run.subscription).not.toHaveBeenCalled()
    expect(run.refreshMe).not.toHaveBeenCalled()
  })

  it('shows vendor support the same countdown with no quote to request, and asks for no subscription', async () => {
    const run = await mount({ role: 'vendor', capabilities: ['settings.branding.manage', 'access.roles.manage'], platform: platform(60) })
    expect(run.notice.value).toMatchObject({ key: 'demo_active', messageKey: 'demo.notice.active' })
    expect(run.notice.value?.action).toBeUndefined()
    expect(run.subscription).not.toHaveBeenCalled()
  })

  it('starts no countdown for a paying tenant', async () => {
    fakeClock()
    const run = await mount({ platform: { state: 'active', is_demo: false, demo_expires_at: null, readable_features: ['inbox.enabled'], writable_features: [] } }, undefined, { path: '/inbox' })
    expect(vi.getTimerCount()).toBe(0)
    expect(run.notice.value).toBeNull()
  })

  it('shows in non_saas too', async () => {
    const run = await mount({ commercial: { mode: 'non_saas' }, platform: platform(60) })
    expect(run.notice.value).toMatchObject({ key: 'demo_active' })
  })

  it.each([
    ['/inbox', ['inbox.enabled'], [], 'demo.notice.activeReadOnly'],
    ['/inbox', ['inbox.enabled'], ['inbox.enabled'], 'demo.notice.active'],
    ['/inbox', [], [], 'demo.notice.active'],
    ['/account', ['inbox.enabled'], [], 'demo.notice.active'],
    // Integrations has no manifest: its settings pages name it by the capability they ask for.
    ['/settings/integrations', ['integrations.enabled'], [], 'demo.notice.activeReadOnly'],
    ['/settings/integrations/keys/4', ['integrations.enabled'], [], 'demo.notice.activeReadOnly'],
    ['/settings/integrations/communications', ['integrations.enabled'], [], 'demo.notice.activeReadOnly'],
    // Foundation pages: `/` asks only for `liwan.internal`, which also opens chat.
    ['/', ['chat.enabled', 'integrations.enabled'], [], 'demo.notice.active'],
    ['/settings/company', ['chat.enabled', 'integrations.enabled'], [], 'demo.notice.active'],
  ])('words the notice on %s by what is readable %j and writable %j', async (path, readable, writable, messageKey) => {
    const run = await mount({ platform: platform(60, { readable_features: readable, writable_features: writable }) }, undefined, { path })
    expect(run.notice.value).toMatchObject({ messageKey })
  })

  /** A demo one tick past zero whose re-read of `me` fails as given: `useMe` empties `me` on every error. */
  async function failedAtZero(failure: unknown) {
    const reload = vi.fn()
    vi.stubGlobal('window', { location: { reload } })
    fakeClock()
    const ended = vi.fn()
    onSessionEnd(ended)
    const run = await mount({ platform: platform(0.5) }, undefined, { refresh: async () => { run.error.value = failure; run.me.value = null } })
    await vi.advanceTimersByTimeAsync(30_000)
    expect(run.refreshMe).toHaveBeenCalledTimes(1)
    return { ...run, ended, reload }
  }

  it.each([401, 403])('reports the demo expired when the re-read at zero is refused with %s', async statusCode => {
    const run = await failedAtZero({ statusCode })
    expect(run.ended).toHaveBeenCalledWith('demo_expired')
    expect(run.reload).not.toHaveBeenCalled()
  })

  it.each([429, 503])('waits for the next tick on a %s, and shows the banner again once me answers', async statusCode => {
    const run = await failedAtZero({ statusCode })
    const last = platform(0)
    expect(run.ended).not.toHaveBeenCalled()
    expect(run.reload).not.toHaveBeenCalled()
    run.refreshMe.mockImplementation(async () => { run.error.value = undefined; run.me.value = { id: 1, company: { id: 2 }, capabilities: [], platform: last, commercial: { mode: 'saas' } } })
    await vi.advanceTimersByTimeAsync(30_000)
    expect(run.refreshMe).toHaveBeenCalledTimes(2)
    expect(run.notice.value).toMatchObject({ key: 'demo_active', params: { time: '00:00' } })
  })

  it('loads the page again when the re-read gets no HTTP answer at all', async () => {
    // What useFetch hands over for a network failure: a synthesized 500 around the transport error.
    const run = await failedAtZero(createError(new TypeError('Failed to fetch')))
    expect(run.reload).toHaveBeenCalledTimes(1)
    expect(run.ended).not.toHaveBeenCalled()
  })

  it('keeps the banner at 00:00 and asks again while the server still answers (a device clock that runs ahead)', async () => {
    vi.stubGlobal('window', {})
    fakeClock()
    const ended = vi.fn()
    onSessionEnd(ended)
    const run = await mount({ platform: platform(0.5) })
    await vi.advanceTimersByTimeAsync(60_000)
    expect(run.refreshMe).toHaveBeenCalledTimes(2)
    expect(run.notice.value).toMatchObject({ params: { time: '00:00' }, severity: 'warning' })
    expect(ended).not.toHaveBeenCalled()
  })

  it('stops the tick when the layout is gone', async () => {
    fakeClock()
    await mount({ platform: platform(60) })
    expect(vi.getTimerCount()).toBe(1)
    scopes.splice(0).forEach(scope => scope.stop())
    expect(vi.getTimerCount()).toBe(0)
  })
})
