import type { Agreement } from '@liwan/commercial-contracts'
import { afterEach, expect, it, vi } from 'vitest'
import { reactive, ref } from 'vue'
import * as subscriptions from '../../utils/vendorSubscriptions'
import * as ownerOnly from '../../utils/ownerOnly'
import * as commercial from '../../utils/vendorCommercial'
import * as deletion from '../../utils/vendorDeletion'
import * as agreementUtils from '../../utils/vendorAgreements'
import * as clients from '../../utils/vendorClients'
import { attentionTab } from '../../utils/vendorAttention'
import { entitledSelections } from '../../utils/vendorEntitlement'
import { customerDisplayBadge, operationStatusBadge } from '../../utils/vendorBadges'
import { invoiceStatusBadge } from '@liwan/commercial-ui/app/utils/commercialBadges'
import { formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { formatBusinessDate, formatBusinessDateTime, formatLastServiceDay } from '../../utils/vendorTime'
import { dealAgreement } from '../../__tests__/dealFixtures'
import { mountPage } from '../../__tests__/pageHarness'

const mounted: { stop: () => void }[] = []
afterEach(() => mounted.splice(0).forEach(page => page.stop()))

const customer = { id: 'c1', name: 'Acme', tenant_id: 't1', subscription: null }

async function customerPage(path: string, query: Record<string, string> = {}, options: { grants?: string[], subscription?: unknown, agreements?: Agreement[], deletion?: object, workspace?: string } = {}) {
  const route = reactive({ path, query, params: { id: 'c1' }, fullPath: path })
  const api = {
    customer: vi.fn(async () => ({ ...customer, subscription: options.subscription ?? null })), subscription: vi.fn(async () => null), branches: vi.fn(async () => null), usage: vi.fn(async () => null),
    listInvoices: vi.fn(async () => ({ items: [], total: 0 })), attention: vi.fn(async (_customerId: string): Promise<{ items: ReturnType<typeof attentionItem>[], total: number, counts: object }> => ({ items: [], total: 0, counts: {} })), tenantDeletionRun: vi.fn(async () => ({ run: options.deletion ? { request: options.deletion } : null })),
  }
  const catalog = { releases: vi.fn(async () => []) }
  const deals = { listAll: vi.fn(async () => options.agreements ?? []) }
  const tenantId = ref('')
  const page = await mountPage('customers/[id].vue', {
    ...subscriptions, ...ownerOnly, ...commercial, ...deletion, ...clients, ...agreementUtils, attentionTab, entitledSelections, customerDisplayBadge, operationStatusBadge, invoiceStatusBadge, formatCommercialMoney, formatBusinessDate, formatBusinessDateTime, formatLastServiceDay,
    useI18n: () => ({ t: (key: string, params?: Record<string, unknown>) => (params?.date || params?.due ? `${key} ${params.date ?? params.due}` : key), locale: ref('en') }),
    createError: (e: unknown) => e, useCopyLink: () => ({}),
    useVendorTenant: (id: { value: string }) => { tenantId.value = id.value; return { data: ref(options.workspace ? { status: options.workspace } : null), error: ref(null), pending: ref(false), refresh: vi.fn() } },
    useTenantRecentOperations: () => ({ data: ref([]), error: ref(null), refresh: vi.fn() }),
    useWorkspaceProvisioning: () => ({ error: null, provisioning: null, loginUrl: null, refreshNow: vi.fn() }),
    useRoute: () => route, useVendorContext: () => ({ can: (grant: string) => !options.grants || options.grants.includes(grant) }),
    useVendorSubscriptions: () => api, useVendorCommercial: () => catalog, useVendorAgreements: () => deals,
  })
  mounted.push(page)
  return { page, route, api, catalog, deals }
}
const ownSubscription = { id: 's1', current_period: null, applied: null, target: null, pending_order: null, revision: 1, auto_renew: { enabled: false, consent_at: null, payment_method: null } }
function attentionItem(kind: string) { return { kind, customer_id: 'c1', tenant_id: 't1', operation_id: null, invoice_id: null, agreement_id: null, name: 'Acme', since: '2026-11-01T00:00:00Z', detail: null } }

it('names the last day of service of a cancelled renewal and of a deletion, as the agreement does', async () => {
  const titles = async (options: Parameters<typeof customerPage>[2]) => {
    const { page } = await customerPage('/customers/c1', { tab: 'subscription' }, options)
    return (await page.rendered()).captured.map(node => String(node.props.title ?? '').replace(/[\u2066-\u2069]/g, ''))
  }
  const subscription = { ...ownSubscription, state: 'active', renewal_at: '2027-04-01', cancellation: { effective_on: '2027-04-01', requested_by: 'customer', requested_at: '2027-03-10T08:00:00Z' } }
  expect(await titles({ subscription })).toContain('vendor.customers.renewalCancel.endsNotice 31/03/2027')
  // An end at midnight leaves the day before; one later in the day is that day.
  for (const due_at of ['2027-05-10T21:00:00Z', '2027-05-10T09:00:00Z']) {
    const deletion = { state: 'confirmed', requested_at: '2027-03-10T08:00:00Z', confirmed_at: '2027-03-10T08:05:00Z', due_at, hold_until: null, deleting_at: null, deleted_at: null, renewal_outcome: null }
    expect(await titles({ subscription: ownSubscription, deletion }), due_at).toContain('vendor.customers.deletion.confirmed 10/05/2027')
  }
})

it('guards the renewal and card reasons of the customer page', async () => {
  const { page } = await customerPage('/customers/c1')
  const guard = async () => (await page.rendered()).captured.find(node => node.name === 'SharedUnsavedChanges')
  expect((await guard())?.props.dirty).toBe(false)
  page.state.renewalReason.value = 'Customer asked'
  expect((await guard())?.props.dirty).toBe(true)
  page.state.closeRenewal(); expect((await guard())?.props.dirty).toBe(false)
  page.state.cardReason.value = 'Card was lost'
  expect((await guard())?.props.dirty).toBe(true)
})

it('sends no request for the customer while a child route (an agreement) is shown, and loads it when the operator goes back', async () => {
  const { page, route, api, catalog, deals } = await customerPage('/customers/c1/agreements/new')
  expect(api.customer).not.toHaveBeenCalled()
  expect(api.listInvoices).not.toHaveBeenCalled()
  expect(api.tenantDeletionRun).not.toHaveBeenCalled()
  expect(deals.listAll).not.toHaveBeenCalled()
  expect(catalog.releases).not.toHaveBeenCalled()
  route.path = '/customers/c1'
  await new Promise(resolve => setTimeout(resolve, 0))
  expect(api.customer).toHaveBeenCalledTimes(1)
  expect(api.tenantDeletionRun).toHaveBeenCalledTimes(1)
  expect(deals.listAll).toHaveBeenCalledTimes(1)
  void page
})

it('shows the open attention items of this customer, with their reason, at the top of the tab they are resolved on', async () => {
  const { page, api } = await customerPage('/customers/c1', { tab: 'subscription' })
  api.attention.mockResolvedValue({ items: [attentionItem('billing_blocked'), attentionItem('stalled_activation')], total: 2, counts: {} })
  await page.state.refreshExtra()
  expect(api.attention).toHaveBeenCalledWith('c1')
  const list = (await page.rendered()).captured.filter(node => node.name === 'VendorAttentionList')
  expect(list).toHaveLength(1)
  expect(list[0]!.props.items.map((i: { kind: string }) => i.kind)).toEqual(['billing_blocked'])
})

it('counts the attention days from the time the data was loaded, not from when the page was set up', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  try {
    vi.setSystemTime(new Date('2026-11-22T08:00:00Z'))
    const { page, api } = await customerPage('/customers/c1', { tab: 'subscription' })
    api.attention.mockResolvedValue({ items: [attentionItem('billing_blocked')], total: 1, counts: {} })
    vi.setSystemTime(new Date('2026-11-25T08:00:00Z'))
    await page.state.refreshExtra()
    const list = (await page.rendered()).captured.find(node => node.name === 'VendorAttentionList')
    expect((list!.props.now as Date).toISOString()).toBe('2026-11-25T08:00:00.000Z')
  } finally { vi.useRealTimers() }
})

it('shows no attention block when the customer has nothing open', async () => {
  const { page } = await customerPage('/customers/c1', { tab: 'subscription' })
  expect((await page.rendered()).captured.some(node => node.name === 'VendorAttentionList')).toBe(false)
})

const startsDeal = async (page: Awaited<ReturnType<typeof customerPage>>['page']) => (await page.rendered()).captured.some(node => node.name === 'UButton' && node.props.to === page.state.dealTo.value)
it('lists the agreements newest first and offers a new one only to a seller, and only while none is in progress', async () => {
  const agreements = [dealAgreement({ status: 'active' }), dealAgreement({ version: 2, status: 'superseded' })]
  const { page } = await customerPage('/customers/c1', { tab: 'subscription' }, { subscription: ownSubscription, agreements })
  const { captured } = await page.rendered()
  expect(captured.find(node => node.name === 'VendorAgreementList')?.props.agreements.map((a: Agreement) => a.version)).toEqual([2, 1])
  expect(await startsDeal(page)).toBe(true)
  const open = await customerPage('/customers/c1', { tab: 'subscription' }, { subscription: ownSubscription, agreements: [dealAgreement()] })
  expect(await startsDeal(open.page)).toBe(false)
  // A cancelled customer comes back with a new agreement, unless it asked to delete its workspace.
  const back = async (deletion: object | null) => (await customerPage('/customers/c1', { tab: 'subscription' }, { subscription: { ...ownSubscription, state: 'cancelled', deletion }, agreements: [dealAgreement({ status: 'ended' })] })).page
  const returning = await back(null)
  expect(await startsDeal(returning)).toBe(true); expect((await returning.rendered()).html).toContain('vendor.agreements.newTitle')
  // Its workspace reads as read-only, whatever the registry says; a running one as the registry says.
  const badge = async (state: string) => (await (await customerPage('/customers/c1', {}, { subscription: { ...ownSubscription, state }, workspace: 'active' })).page.rendered()).captured.map(node => String(node.props.label ?? ''))
  expect(await badge('cancelled')).toContain('vendor.customers.workspaceReadOnly')
  expect(await badge('active')).not.toContain('vendor.customers.workspaceReadOnly')
  // What ended is not stopped again.
  const running = (await customerPage('/customers/c1', { tab: 'subscription' }, { subscription: { ...ownSubscription, state: 'active' }, agreements })).page
  expect((await running.rendered()).captured.some(node => node.props['data-testid'] === 'suspend-subscription')).toBe(true)
  expect((await returning.rendered()).captured.some(node => node.props['data-testid'] === 'suspend-subscription')).toBe(false)
  expect(await startsDeal(await back({ state: 'requested', requested_at: '2027-03-10T08:00:00Z', confirmed_at: null, due_at: null, hold_until: null }))).toBe(false)
  const reader = await customerPage('/customers/c1', { tab: 'subscription' }, { grants: ['vendor.read'], subscription: ownSubscription, agreements })
  expect(reader.deals.listAll).not.toHaveBeenCalled(); expect(await startsDeal(reader.page)).toBe(false)
})
