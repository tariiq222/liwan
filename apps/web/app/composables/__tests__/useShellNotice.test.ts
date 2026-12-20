import { afterEach, expect, it, vi } from 'vitest'
import { createSSRApp, effectScope, ref, type EffectScope } from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { useRefreshShellNotice, useShellNotice } from '../useShellNotice'

const scopes: EffectScope[] = [], clients: QueryClient[] = []
afterEach(() => { scopes.splice(0).forEach(scope => scope.stop()); clients.splice(0).forEach(client => client.clear()); vi.unstubAllGlobals() })

const view = (over: Record<string, unknown> = {}) => ({ state: 'trialing', trial_ends_at: new Date(Date.now() + 2 * 86_400_000).toISOString(), grace_ends_at: null, cancellation: null, ...over })
async function mount(meOver: Record<string, unknown>, subscription = vi.fn(async () => view()), path = '/crm', billing: { invoices?: unknown; bankTransfer?: unknown } = {}) {
  const me = ref({ id: 1, company: { id: 2 }, capabilities: [], read_only: false, is_root_company: true, platform: { state: 'active' }, commercial: { mode: 'saas' }, ...meOver })
  vi.stubGlobal('useMe', () => ({ me: { get value() { return me.value } } }))
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useSubscriptionApi', () => ({ subscription, ...billing }))
  vi.stubGlobal('useRoute', () => ({ path }))
  const qc = new QueryClient(), scope = effectScope(), app = createSSRApp({ render: () => null })
  clients.push(qc); scopes.push(scope); app.use(VueQueryPlugin, { queryClient: qc })
  const api = app.runWithContext(() => scope.run(() => ({ ...useShellNotice(), refresh: useRefreshShellNotice() }))!)
  await new Promise(resolve => setTimeout(resolve, 20))
  return { subscription, ...api }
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
  expect(run.notice.value).toMatchObject({ key: 'trial_ending', action: { to: '/subscription' } })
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

it('says nothing about the trial ending while finance reviews a transfer of the first invoice', async () => {
  const billing = { invoices: vi.fn(async () => ({ items: [{ id: 'inv-1', status: 'issued' }] })), bankTransfer: vi.fn(async () => ({ transfer_under_review: true })) }
  const run = await mount({ capabilities: ['settings.branding.manage'] }, undefined, '/crm', billing)
  expect(billing.bankTransfer).toHaveBeenCalledWith('inv-1')
  expect(run.notice.value).toBeNull()
  // The same trial with nothing under review still warns.
  const plain = await mount({ capabilities: ['settings.branding.manage'] }, undefined, '/crm', { invoices: vi.fn(async () => ({ items: [] })), bankTransfer: vi.fn() })
  expect(plain.notice.value).toMatchObject({ key: 'trial_ending' })
})

it('leaves what the subscription pages say to those pages: the banner shows there only what they do not', async () => {
  const onPage = await mount({ capabilities: ['settings.branding.manage'] }, undefined, '/subscription')
  expect(onPage.notice.value).toBeNull()
  // Only the overview carries the notice and the deletion panel: on its sub-pages the banner stays, and a trailing slash is still the overview.
  expect((await mount({ capabilities: ['settings.branding.manage'] }, undefined, '/subscription/')).notice.value).toBeNull()
  for (const path of ['/subscription/branches', '/subscription/invoices', '/subscription/invoices/inv-1', '/subscription/requests/new', '/subscriptions']) {
    expect((await mount({ capabilities: ['settings.branding.manage'] }, undefined, path)).notice.value, path).toMatchObject({ key: 'trial_ending' })
  }
  expect((await mount({ capabilities: ['settings.branding.manage'] }, undefined, '/crm')).notice.value).toMatchObject({ key: 'trial_ending' })
  // A seat read-only notice is not said by those pages, so it stays.
  expect((await mount({ capabilities: ['settings.branding.manage'], read_only: true }, undefined, '/subscription')).notice.value).toMatchObject({ key: 'user_read_only' })
})

it('B8: a stopped workspace with no subscription invoice open is not told to pay; a top-up beside it is no invoice', async () => {
  const stopped = vi.fn(async () => view({ state: 'suspended', trial_ends_at: null }))
  const none = await mount({ capabilities: ['settings.branding.manage'], platform: { state: 'payment_suspended' } }, stopped, '/crm', { invoices: vi.fn(async () => ({ items: [] })), bankTransfer: vi.fn() })
  expect(none.notice.value).toMatchObject({ key: 'payment_suspended', messageKey: 'subscription.notice.paymentSuspended.noInvoice.manager', action: { to: '/subscription/requests/new' } })
  const topup = { id: 'inv-t', status: 'issued', lines: [{ kind: 'ai_topup' }, { kind: 'tax' }] }
  const beside = await mount({ capabilities: ['settings.branding.manage'], platform: { state: 'payment_suspended' } }, stopped, '/crm', { invoices: vi.fn(async () => ({ items: [topup] })), bankTransfer: vi.fn() })
  expect(beside.notice.value).toMatchObject({ messageKey: 'subscription.notice.paymentSuspended.noInvoice.manager' })
  const open = await mount({ capabilities: ['settings.branding.manage'], platform: { state: 'payment_suspended' } }, stopped, '/crm', { invoices: vi.fn(async () => ({ items: [{ id: 'inv-1', status: 'issued', lines: [] }] })), bankTransfer: vi.fn(async () => ({})) })
  expect(open.notice.value).toMatchObject({ messageKey: 'subscription.notice.paymentSuspended.manager', action: { to: '/subscription' } })
})

it('B8: the deletion banner of a stopped workspace stays on a subscription page for a reader without the deletion panel', async () => {
  const due = new Date(Date.now() + 90 * 86_400_000).toISOString()
  const stopped = vi.fn(async () => view({ state: 'suspended', trial_ends_at: null, deletion: { state: 'confirmed', due_at: due, hold_until: null } }))
  const withPanel = await mount({ capabilities: ['settings.branding.manage', 'settings.company.vat.manage'], platform: { state: 'active' } }, stopped, '/subscription')
  expect(withPanel.notice.value?.key).not.toBe('workspace_deletion')
  const without = await mount({ capabilities: ['settings.branding.manage'], platform: { state: 'active' } }, stopped, '/subscription')
  expect(without.notice.value).toMatchObject({ key: 'workspace_deletion' })
})

it('an ended subscription with a new agreement asks to pay it, and for nothing while its transfer is reviewed', async () => {
  const ended = (order: unknown) => vi.fn(async () => view({ state: 'cancelled', trial_ends_at: null, pending_order: order }))
  const unpaid = { payment_state: 'awaiting_payment' }
  const billing = (underReview: boolean) => ({ invoices: vi.fn(async () => ({ items: [{ id: 'inv-2', status: 'issued' }] })), bankTransfer: vi.fn(async () => ({ transfer_under_review: underReview })) })
  const me = { capabilities: ['settings.branding.manage'], platform: { state: 'payment_suspended' } }
  expect((await mount(me, ended(unpaid), '/crm', billing(false))).notice.value).toMatchObject({ messageKey: 'subscription.notice.ended.offer.manager', action: { to: '/subscription' } })
  const reviewed = await mount(me, ended(unpaid), '/crm', billing(true))
  expect(reviewed.notice.value).toMatchObject({ key: 'subscription_ended', messageKey: 'subscription.bankTransfer.review.pending' }); expect(reviewed.notice.value?.action).toBeUndefined()
  // With no new agreement the invoices of the ended subscription are not read at all.
  const old = billing(false)
  expect((await mount(me, ended(null), '/crm', old)).notice.value).toMatchObject({ messageKey: 'subscription.notice.ended.manager' })
  expect(old.invoices).not.toHaveBeenCalled()
})
