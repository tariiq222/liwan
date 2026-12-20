import { computed, nextTick, reactive, ref, watch } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { normalizeWorkspaceSlug, workspaceSlugSchema, type Agreement } from '@liwan/commercial-contracts'
import { AGREEMENT_FLOWS } from '@liwan/commercial-contracts/testing'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { dealAgreement, dealId, dealRelease, dealTerms, guidePrice } from '../../__tests__/dealFixtures'
import { mountPage } from '../../__tests__/pageHarness'
import { useDealForm } from '../../composables/useDealForm'
import { failureKey } from '../../composables/useStepUp'
import * as agreements from '../../utils/vendorAgreements'
import * as guide from '../../utils/vendorGuidePrices'
import * as commercial from '../../utils/vendorCommercial'
import * as subscriptions from '../../utils/vendorSubscriptions'
import { tierLabel } from '../../utils/catalogLabels'
import { ownerOnlyAccess } from '../../utils/ownerOnly'
import { isLeadConflict, leadErrorKey } from '../../utils/vendorLeads'
import { publishedVersions } from '../../utils/vendorCatalogVersions'
import { limitWords } from '../../utils/vendorAgreementFlow'
import { formatBusinessDate, formatBusinessDateTime } from '../../utils/vendorTime'

for (const [name, value] of Object.entries({ computed, reactive, ref, watch })) vi.stubGlobal(name, value)
const useI18n = () => ({ t: (key: string) => key, te: () => true })
vi.stubGlobal('useI18n', useI18n)
const mounted: { stop: () => void }[] = []
afterEach(() => mounted.splice(0).forEach(page => page.stop()))
const SELLER = ['vendor.read', 'vendor.subscriptions.manage', 'vendor.tenants.manage']
const refusal = (code: string, status = 409) => ({ status, data: { code } })
const common = (grants: string[]) => ({
  ...agreements, ...commercial, ...subscriptions, safeReturnTo, useDealForm, formatBusinessDate, formatBusinessDateTime, limitWords, useI18n, createError: (e: unknown) => e,
  useVendorContext: () => ({ can: (grant: string) => grants.includes(grant), sharedOnboardingEnabled: ref(true), ready: Promise.resolve() }),
})

describe('a draft agreement', () => {
  async function draftPage(first: Agreement = dealAgreement(), grants = SELLER) {
    let stored = first
    const data = ref<Record<string, unknown> | null>(null)
    const load = () => { data.value = { customer: { id: dealId(10), name: 'Noor Trading', tenant_id: dealId(11) }, subscription: null, agreements: [stored], releases: [dealRelease], guidePrices: { items: [], total: 0, ai_default_units: 1000 }, loadedAt: new Date() } }
    load()
    const api = { update: vi.fn(async () => stored), issue: vi.fn(async () => ({})), approve: vi.fn(async () => stored), sendBack: vi.fn(async () => stored), discard: vi.fn(async () => stored), withdraw: vi.fn(async () => stored) }
    const billing = { requestRefund: vi.fn(async () => ({})) }
    const page = await mountPage('customers/[id]/agreements/[agreementId].vue', {
      ...common(grants), useVendorAgreements: () => api, useVendorSubscriptions: () => billing, useRoute: () => ({ params: { id: dealId(10), agreementId: first.id }, query: {}, fullPath: `/customers/${dealId(10)}/agreements/${first.id}` }),
      useDealContext: async () => ({ data, error: ref(null), pending: ref(false), refresh: async () => load(), release: computed(() => dealRelease), base: computed(() => null) }),
    })
    mounted.push(page)
    const ids = async () => [...(await page.rendered()).html.matchAll(/data-testid="([\w-]+)"/g)].map(m => m[1]).concat((await page.rendered()).captured.map(node => node.props['data-testid']).filter(Boolean))
    return { page, api, billing, ids, store: (next: Agreement) => { stored = next } }
  }

  it('keeps one key for issuing until the call succeeds, and takes another once the draft changed', async () => {
    const { page, api, store } = await draftPage()
    api.issue.mockRejectedValueOnce({ status: 503 }).mockRejectedValueOnce({ status: 503 })
    await page.state.issue(); await page.state.issue()
    const keyOf = (n: number) => (api.issue.mock.calls[n] as unknown as [string, { idempotency_key: string, edit_revision: number }])[1]
    expect(keyOf(1)).toEqual(keyOf(0))
    store(dealAgreement({ edit_revision: 2, terms: dealTerms({ users: 8 }) }))
    await page.state.loadNewer()
    await page.state.issue()
    expect(keyOf(2).edit_revision).toBe(2); expect(keyOf(2).idempotency_key).not.toBe(keyOf(0).idempotency_key)
    expect(page.state.issueKey.value).toBeNull()
  })

  it('offers the newer version on a conflict and keeps what was typed', async () => {
    const { page, api, ids, store } = await draftPage()
    page.state.form.draft.users = '8'
    api.update.mockRejectedValueOnce(refusal('revision_conflict'))
    await page.state.save()
    expect(await ids()).toContain('agreement-load-newer')
    store(dealAgreement({ edit_revision: 2, terms: dealTerms({ users: 6 }) }))
    await page.state.loadNewer()
    expect(page.state.form.draft.users).toBe('8'); expect(await ids()).toContain('agreement-merged')
    await page.state.save()
    expect(api.update).toHaveBeenLastCalledWith(dealId(20), { edit_revision: 2, terms: dealTerms({ users: 8 }) })
  })

  it('neither issues nor offers to while edits are unsaved', async () => {
    const { page, api } = await draftPage()
    page.state.form.draft.users = '8'
    const issue = (await page.rendered()).captured.find(node => node.props['data-testid'] === 'agreement-issue')
    expect(issue?.props.disabled).toBe(true)
    await page.state.issue()
    expect(api.issue).not.toHaveBeenCalled()
  })

  it('lets only an approver approve a deal below the floor, with a reason and the digest shown', async () => {
    const below = dealAgreement({ needs_approval: true, floor_minor: 55000, flow: AGREEMENT_FLOWS.awaiting_approval })
    const seller = await draftPage(below)
    expect(await seller.ids()).toContain('agreement-waiting'); expect(await seller.ids()).not.toContain('agreement-issue'); expect(await seller.ids()).not.toContain('agreement-approve')
    const owner = await draftPage(below, [...SELLER, 'vendor.deals.approve'])
    expect(await owner.ids()).toContain('agreement-approve')
    owner.page.state.open('approve'); await owner.page.state.withReason('approve')
    expect(owner.api.approve).not.toHaveBeenCalled()
    owner.page.state.reason.value = 'Agreed with the owner'
    await owner.page.state.withReason('approve')
    expect(owner.api.approve).toHaveBeenCalledWith(below.id, { edit_revision: 1, digest: below.digest, reason: 'Agreed with the owner' })
  })

  it('sends a deal back with a reason and the digest shown, and only for who may approve it', async () => {
    const waiting = dealAgreement({ needs_approval: true, flow: AGREEMENT_FLOWS.awaiting_approval })
    expect(await (await draftPage(waiting)).ids()).not.toContain('agreement-send-back')
    const { page, api, ids } = await draftPage(waiting, [...SELLER, 'vendor.deals.approve'])
    expect(await ids()).toContain('agreement-send-back')
    page.state.open('sendBack'); await page.state.withReason('sendBack')
    expect(api.sendBack).not.toHaveBeenCalled()
    page.state.reason.value = 'Raise the amount'
    await page.state.withReason('sendBack')
    expect(api.sendBack).toHaveBeenCalledWith(waiting.id, { edit_revision: 1, digest: waiting.digest, reason: 'Raise the amount' })
  })

  it('shows the owner\'s reason on a returned draft, keeps saving the primary action with approving as the second, and shows neither on another draft', async () => {
    const returned = await draftPage(dealAgreement({ needs_approval: true, flow: AGREEMENT_FLOWS.draft_returned }), [...SELLER, 'vendor.deals.approve'])
    const { html, captured } = await returned.page.rendered()
    expect(captured.some(node => node.props['data-testid'] === 'agreement-returned')).toBe(true)
    expect(captured.find(node => node.props['data-testid'] === 'deal-save')?.props.color).toBe('primary')
    expect(captured.find(node => node.props['data-testid'] === 'agreement-approve')?.props).toMatchObject({ color: 'neutral', variant: 'outline' })
    for (const id of ['agreement-issue', 'agreement-send-back']) expect(html + JSON.stringify(captured.map(node => node.props['data-testid']))).not.toContain(id)
    expect(await (await draftPage()).ids()).not.toContain('agreement-returned')
  })

  it('lets the owner approve a draft that was sent back by mistake, and nobody else', async () => {
    const back = dealAgreement({ needs_approval: true, flow: AGREEMENT_FLOWS.draft_returned })
    expect(await (await draftPage(back)).ids()).not.toContain('agreement-approve')
    const { page, api } = await draftPage(back, [...SELLER, 'vendor.deals.approve'])
    page.state.reason.value = 'Sent back by mistake'
    await page.state.withReason('sendBack'); expect(api.sendBack).not.toHaveBeenCalled()
    await page.state.withReason('approve')
    expect(api.approve).toHaveBeenCalledWith(back.id, { edit_revision: 1, digest: back.digest, reason: 'Sent back by mistake' })
  })

  it('discards a draft after a confirmation, and never an issued agreement', async () => {
    const { page, api, ids } = await draftPage()
    expect(await ids()).toContain('agreement-discard')
    page.state.open('discard'); expect(await ids()).toContain('agreement-confirm')
    await page.state.discard()
    expect(api.discard).toHaveBeenCalledWith(dealId(20), { edit_revision: 1 })
    expect(await (await draftPage(dealAgreement({ status: 'issued', flow: AGREEMENT_FLOWS.awaiting_payment }))).ids()).not.toContain('agreement-discard')
  })

  it('offers the one next action the flow names, to who may take it', async () => {
    const primary = ['agreement-approve', 'agreement-issue', 'agreement-review-transfer', 'agreement-repair']
    const offered = async (name: keyof typeof AGREEMENT_FLOWS, grants = [...SELLER, 'vendor.deals.approve', 'vendor.billing.manage']) => {
      const { stage } = AGREEMENT_FLOWS[name]
      const status = stage === 'awaiting_approval' ? 'draft' : stage === 'scheduled' ? 'issued' : stage
      const { ids } = await draftPage(dealAgreement({ status, flow: AGREEMENT_FLOWS[name] }), grants)
      const shown = await ids(); return primary.filter(id => shown.includes(id))
    }
    expect(await offered('draft')).toEqual(['agreement-issue']); expect(await offered('draft_approved')).toEqual(['agreement-issue'])
    expect(await offered('awaiting_approval')).toEqual(['agreement-approve']); expect(await offered('awaiting_approval', SELLER)).toEqual([])
    expect(await offered('transfer_under_review')).toEqual(['agreement-review-transfer']); expect(await offered('transfer_under_review', SELLER)).toEqual([])
    expect(await offered('active_under_review')).toEqual(['agreement-review-transfer']); expect(await offered('active_under_review', SELLER)).toEqual([])
    expect(await offered('delivery_stalled')).toEqual(['agreement-repair'])
    // The returned draft is the seller's to revise; approving it stays the owner's.
    expect(await offered('draft_returned', SELLER)).toEqual([])
    for (const name of ['awaiting_payment', 'delivering', 'refunded', 'scheduled', 'scheduled_above_usage', 'active', 'active_unpaid', 'active_ending', 'draft_ending', 'scheduled_ending', 'closed'] as const) expect(await offered(name), name).toEqual([])
  })

  it('lets billing give back the money of a paid deal whose setup is late, with a reason, and nobody else', async () => {
    for (const [name, grants, shown] of [['setup_delayed', [...SELLER, 'vendor.billing.manage'], true], ['setup_held', [...SELLER, 'vendor.billing.manage'], false], ['setup_overdue', [...SELLER, 'vendor.billing.manage'], false], ['setup_delayed', SELLER, false], ['delivery_stalled', [...SELLER, 'vendor.billing.manage'], false]] as const) {
      const { ids } = await draftPage(dealAgreement({ status: 'issued', flow: AGREEMENT_FLOWS[name] }), [...grants])
      expect((await ids()).includes('agreement-refund'), `${name} ${grants.length}`).toBe(shown)
    }
    const { page, billing } = await draftPage(dealAgreement({ status: 'issued', flow: AGREEMENT_FLOWS.setup_delayed }), [...SELLER, 'vendor.billing.manage'])
    page.state.open('refund'); page.state.reason.value = 'The customer cannot wait'
    await page.state.confirm('refund')
    expect(billing.requestRefund).toHaveBeenCalledWith('inv-1', { reason: 'The customer cannot wait' })
    expect(page.state.done.value).toBe('vendor.agreements.actions.refund.done')
  })

  it('reviews the transfer on the invoice the flow names, whatever else is open', async () => {
    for (const [status, flow] of [['issued', AGREEMENT_FLOWS.transfer_under_review], ['active', AGREEMENT_FLOWS.active_under_review]] as const) {
      const { page } = await draftPage(dealAgreement({ status, flow: { ...flow, invoice_id: 'inv-7' } }), [...SELLER, 'vendor.billing.manage'])
      const links = (await page.rendered()).captured.filter(node => node.props['data-testid'] === 'agreement-review-transfer')
      expect(links.map(node => (node.props.to as { path: string }).path), status).toEqual(['/invoices/inv-7'])
    }
  })

  it('calls a scheduled agreement refused only when the next step is to withdraw it', async () => {
    const title = async (flow: Agreement['flow']) => (await (await draftPage(dealAgreement({ status: 'issued', flow }))).page.rendered()).captured.find(node => node.props['data-testid'] === 'agreement-scheduled-notice')?.props.title
    expect(await title(AGREEMENT_FLOWS.scheduled_refused)).toBe('vendor.agreements.scheduled.refused.title')
    expect(await title({ ...AGREEMENT_FLOWS.scheduled_deferred, limit: null })).toBe('vendor.agreements.scheduled.deferredUnknown.title')
    expect(await title({ ...AGREEMENT_FLOWS.scheduled, reason: 'deferred' })).toBeUndefined()
  })

  it('puts the decision first where nothing is written, and the form first on a draft under edit', async () => {
    const first = async (agreement: Agreement, grants = SELLER) => (await (await draftPage(agreement, grants)).page.rendered()).captured.find(node => node.name === 'SharedRecordPage')?.props['aside-first']
    const waiting = dealAgreement({ needs_approval: true, flow: AGREEMENT_FLOWS.awaiting_approval })
    expect(await first(waiting, [...SELLER, 'vendor.deals.approve'])).toBe(true); expect(await first(waiting)).toBe(false)
    expect(await first(dealAgreement())).toBe(false); expect(await first(dealAgreement({ status: 'issued', flow: AGREEMENT_FLOWS.scheduled }))).toBe(true)
  })

  it('warns about a scheduled agreement the customer is above, next to withdrawing it', async () => {
    for (const name of ['scheduled_above_usage', 'scheduled_deferred', 'scheduled_refused'] as const) {
      const shown = await (await draftPage(dealAgreement({ status: 'issued', flow: AGREEMENT_FLOWS[name] }))).ids()
      expect(shown, name).toContain('agreement-scheduled-notice'); expect(shown, name).toContain('agreement-withdraw')
    }
    expect(await (await draftPage(dealAgreement({ status: 'issued', flow: AGREEMENT_FLOWS.scheduled }))).ids()).not.toContain('agreement-scheduled-notice')
  })

  it('offers only withdrawing once issued, with a reason', async () => {
    const { page, api, ids } = await draftPage(dealAgreement({ status: 'issued', issued_at: '2026-12-19T08:00:00.000Z' }))
    const shown = await ids()
    expect(shown).toContain('agreement-withdraw'); expect(shown).not.toContain('deal-form'); expect(shown).not.toContain('agreement-issue')
    page.state.open('withdraw'); page.state.reason.value = 'Customer changed their mind'
    await page.state.withReason('withdraw')
    expect(api.withdraw).toHaveBeenCalledWith(dealId(20), { edit_revision: 1, reason: 'Customer changed their mind' })
  })

  it('offers no withdrawing of an issued agreement the server would not take back', async () => {
    const { ids } = await draftPage(dealAgreement({ status: 'issued', issued_at: '2026-12-19T08:00:00.000Z', withdrawable: false }))
    expect(await ids()).not.toContain('agreement-withdraw')
  })
})

describe('a new customer with its deal', () => {
  async function newPage(options: { lead?: Record<string, unknown>, releases?: unknown[] } = {}) {
    const api = { createCustomer: vi.fn(async () => ({ id: dealId(10) })) }
    const deals = { create: vi.fn(async () => dealAgreement()) }
    const leads = { lead: vi.fn(async () => options.lead), linkCustomer: vi.fn(async () => ({})) }
    const navigateTo = vi.fn()
    const asyncRef = async (value: unknown) => ({ data: ref(value), error: ref(null), refresh: vi.fn() })
    const page = await mountPage('customers/new.vue', {
      ...common([...SELLER, 'vendor.leads.manage', 'vendor.operations.run']), ownerOnlyAccess, isLeadConflict, leadErrorKey, publishedVersions, failureKey, workspaceSlugSchema, normalizeWorkspaceSlug, navigateTo,
      useRoute: () => ({ query: options.lead ? { lead: options.lead.id } : {} }), useVendorApi: () => ({ request: vi.fn() }), useVendorSubscriptions: () => api, useVendorAgreements: () => deals, useVendorLeads: () => leads,
      useVendorCatalogVersions: () => ({ load: () => asyncRef([]) }), useDealBook: () => asyncRef({ releases: options.releases ?? [dealRelease], guidePrices: { items: [], total: 0, ai_default_units: 1000 } }),
    })
    mounted.push(page)
    return { page, api, deals, leads, navigateTo }
  }
  const fill = (state: Record<string, any>) => {
    Object.assign(state.form, { name: 'Noor Trading', admin_name: 'Layla Nasser', admin_login: 'layla@noor.example', slug: 'Noor-Trading' })
    Object.assign(state.deal.draft, { apps: ['crm'], recurring: '500' })
  }

  it('sends nothing while a field is wrong, and names each one', async () => {
    const { page, api } = await newPage()
    await page.state.submit()
    expect(api.createCustomer).not.toHaveBeenCalled()
    expect(page.state.deal.summary.value.map((item: { field: string }) => item.field)).toEqual(expect.arrayContaining(['name', 'admin_name', 'admin_login', 'slug', 'apps', 'recurring_minor']))
  })

  it('creates the customer once, whatever fails after it, then opens the draft', async () => {
    const { page, api, deals, navigateTo } = await newPage()
    fill(page.state)
    deals.create.mockRejectedValueOnce({ status: 503 })
    await page.state.submit()
    expect(api.createCustomer).toHaveBeenCalledWith({ name: 'Noor Trading', admin_name: 'Layla Nasser', admin_login: 'layla@noor.example', slug: 'noor-trading', request_id: expect.any(String) })
    const identity = (await page.rendered()).captured.filter(node => node.name === 'UInput').slice(0, 4)
    expect(identity.every(node => node.props.disabled)).toBe(true)
    await page.state.submit()
    expect(api.createCustomer).toHaveBeenCalledTimes(1); expect(deals.create).toHaveBeenCalledTimes(2)
    expect(navigateTo).toHaveBeenCalledWith(agreements.agreementPath(dealId(10), dealId(20)))
  })

  it('retries a lost customer answer with the same request id, and shows a taken address at its field', async () => {
    const { page, api } = await newPage()
    fill(page.state)
    api.createCustomer.mockRejectedValueOnce({ status: 503 }).mockRejectedValueOnce(refusal('workspace_slug_unavailable'))
    await page.state.submit(); await page.state.submit()
    const ids = api.createCustomer.mock.calls.map(call => (call as unknown as [{ request_id: string }])[0].request_id)
    expect(ids[1]).toBe(ids[0])
    expect(page.state.deal.errors.value.slug).toBe('vendor.commercialErrors.workspace_slug_unavailable')
    page.state.form.slug = 'noor-two'; await nextTick()
    expect(page.state.deal.errors.value.slug).toBeUndefined()
  })

  it('starts from a lead and ties it to the customer before the draft, never twice', async () => {
    const lead = { id: dealId(30), name: 'Layla Nasser', company: 'Noor Trading', email: 'layla@noor.example', users: 12, revision: 4, customer: null }
    const { page, deals, leads } = await newPage({ lead })
    expect(page.state.form).toMatchObject({ name: 'Noor Trading', admin_name: 'Layla Nasser', admin_login: 'layla@noor.example' }); expect(page.state.deal.draft.users).toBe('12')
    expect(page.state.dirty.value).toBe(false)
    fill(page.state)
    leads.linkCustomer.mockRejectedValueOnce(refusal('conflict'))
    await page.state.submit()
    expect(deals.create).not.toHaveBeenCalled(); expect(page.state.leadFailure.value).toBe('vendor.leads.errors.conflict')
    deals.create.mockRejectedValueOnce({ status: 503 })
    await page.state.submit(); await page.state.submit()
    expect(leads.linkCustomer).toHaveBeenCalledTimes(2); expect(leads.linkCustomer).toHaveBeenCalledWith(dealId(30), { revision: 4, customer_id: dealId(10) })
  })

  it('stops before any write when no applications release exists', async () => {
    const { page } = await newPage({ releases: [] })
    const submit = (await page.rendered()).captured.find(node => node.props['data-testid'] === 'customer-submit')
    expect(submit?.props.disabled).toBe(true)
  })
})

describe('the guide prices page', () => {
  async function guidePage(prices = [guidePrice('user', 3000, 2500, 3)], grants = [...SELLER, 'vendor.pricing.manage']) {
    const api = { guidePrices: vi.fn(async () => ({ items: prices, total: prices.length, ai_default_units: 1000 })), saveGuidePrices: vi.fn(async (body: { items: unknown[] }) => ({ items: body.items, total: body.items.length, ai_default_units: 1000 })) }
    const page = await mountPage('catalog/guide-prices.vue', { ...common(grants), ...guide, tierLabel, useI18n: () => ({ t: (key: string) => key, te: () => false, locale: ref('en') }), useVendorAgreements: () => api, useVendorCommercial: () => ({ releases: async () => [dealRelease] }) })
    mounted.push(page)
    const ids = async () => (await page.rendered()).captured.map(node => node.props['data-testid']).filter(Boolean)
    return { page, api, ids }
  }
  it('says every deal needs approval while the table is empty', async () => {
    expect(await (await guidePage([])).ids()).toContain('guide-prices-empty')
    expect(await (await guidePage()).ids()).not.toContain('guide-prices-empty')
  })
  it('replaces the whole table with a reason, and stops at a wrong row of the other unit', async () => {
    const { page, api } = await guidePage()
    const yearly = page.state.rows.value.find((row: { item: string, unit: string }) => row.item === 'app:crm' && row.unit === 'year')
    yearly.guide = '100'; yearly.floor = '200'
    page.state.reason.value = 'Yearly price of the application'
    await page.state.save()
    expect(api.saveGuidePrices).not.toHaveBeenCalled(); expect(page.state.unit.value).toBe('year')
    yearly.floor = '90'
    await page.state.save()
    expect(api.saveGuidePrices).toHaveBeenCalledWith({ items: [guidePrice('user', 3000, 2500, 3), guidePrice('app:crm', 10000, 9000, 0, 'year')], reason: 'Yearly price of the application' })
    expect(page.state.dirty.value).toBe(false)
  })
  it('is read-only without the pricing grant', async () => {
    const { page, api } = await guidePage(undefined, SELLER)
    expect((await page.rendered()).captured.filter(node => node.name === 'UInput').every(node => node.props.disabled)).toBe(true)
    page.state.rows.value[0].guide = '5'
    await page.state.save()
    expect(api.saveGuidePrices).not.toHaveBeenCalled()
  })
})
