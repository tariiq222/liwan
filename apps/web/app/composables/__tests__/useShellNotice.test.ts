import { afterEach, describe, expect, it, vi } from 'vitest'
import { createSSRApp, effectScope, ref, type EffectScope } from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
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
  const refresh = vi.fn(options.refresh ?? (async () => {}))
  vi.stubGlobal('useMe', () => ({ me: { get value() { return me.value } }, refresh }))
  vi.stubGlobal('useRoute', () => ({ path: options.path ?? '/' }))
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useSubscriptionApi', () => ({ subscription }))
  const qc = new QueryClient(), scope = effectScope(), app = createSSRApp({ render: () => null })
  clients.push(qc); scopes.push(scope); app.use(VueQueryPlugin, { queryClient: qc })
  const api = app.runWithContext(() => scope.run(() => ({ ...useShellNotice(), refresh: useRefreshShellNotice() }))!)
  await new Promise(resolve => setTimeout(resolve, 20))
  return { subscription, me, refresh, ...api }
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
    expect(run.refresh).not.toHaveBeenCalled()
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
  ])('words the notice on %s by what is readable %j and writable %j', async (path, readable, writable, messageKey) => {
    const run = await mount({ platform: platform(60, { readable_features: readable, writable_features: writable }) }, undefined, { path })
    expect(run.notice.value).toMatchObject({ messageKey })
  })

  it('reads me again at zero and reports the demo expired when the session no longer answers', async () => {
    vi.stubGlobal('window', {})
    fakeClock()
    const ended = vi.fn()
    onSessionEnd(ended)
    const run = await mount({ platform: platform(1) }, undefined, { refresh: async () => { run.me.value = null } })
    await vi.advanceTimersByTimeAsync(30_000)
    expect(run.refresh).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(30_000)
    expect(run.refresh).toHaveBeenCalledTimes(1)
    expect(ended).toHaveBeenCalledWith('demo_expired')
  })

  it('keeps the banner at 00:00 and asks again while the server still answers (a device clock that runs ahead)', async () => {
    vi.stubGlobal('window', {})
    fakeClock()
    const ended = vi.fn()
    onSessionEnd(ended)
    const run = await mount({ platform: platform(0.5) })
    await vi.advanceTimersByTimeAsync(60_000)
    expect(run.refresh).toHaveBeenCalledTimes(2)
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
