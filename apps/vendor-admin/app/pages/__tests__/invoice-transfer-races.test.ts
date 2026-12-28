import { afterEach, describe, expect, it, vi } from 'vitest'
import { invoiceStatusBadge } from '@liwan/commercial-ui/app/utils/commercialBadges'
import { formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { mountPage } from '../../__tests__/pageHarness'
import { transferBindings } from '../../__tests__/transferBindings'
import * as subscriptions from '../../utils/vendorSubscriptions'
import * as ownerOnly from '../../utils/ownerOnly'
import * as stuckRefund from '../../utils/stuckRefund'
import * as vendorCommercial from '../../utils/vendorCommercial'
import { adjustmentStatusBadge, paymentAttemptBadge } from '../../utils/vendorBadges'
import { formatBusinessDate, formatBusinessDateTime } from '../../utils/vendorTime'

// The invoice page when the server's answer changes under an open form: a transfer is recorded by someone else, or another reviewer decides first.
const mounted: { stop: () => void }[] = []
afterEach(() => mounted.splice(0).forEach(page => page.stop()))

const sar = (minor: number) => ({ currency: 'SAR', exponent: 2, minor })
const base = { id: 'inv1', number: 'INV-1', order_id: 'o1', customer_id: 'c1', customer_name: 'x', kind: 'initial', currency: 'SAR', lines: [], subtotal: sar(100), tax: sar(0), total: sar(100),
  period_start: '2026-10-02', period_end: '2026-11-02', issued_at: null, due_at: null, paid_at: null, tax_label: null, adjustments: [], bank_transfer_claim: null,
  refund: { refundable: false, first_payment: false, until: null, window_days: 14, locks_subscription: false }, voidable: false, void_block: null, transfer_review: null }
const review = (over: Record<string, unknown> = {}) => ({ state: 'pending', activated: true, receipt_id: 'r1', reference: 'REF', value_date: '2026-12-18', recorded_by: 'account:9', recorded_by_name: 'Sales',
  reviewed_by: null, reviewed_by_name: null, reviewed_at: null, reason_code: null, replacement_invoice_id: null, ...over })
const refuse = (code: string) => Object.assign(new Error(code), { statusCode: 409, data: { code } })

async function mountInvoice(initial: Record<string, unknown>) {
  const state = { current: initial }
  const api = { invoice: vi.fn(async () => state.current), paymentAttempts: vi.fn(async () => ({ items: [], total: 0 })), reviewTransfer: vi.fn<(id: string, body: unknown) => Promise<unknown>>() }
  const page = await mountPage('invoices/[id].vue', {
    ...transferBindings, ...subscriptions, ...ownerOnly, ...stuckRefund, ...vendorCommercial, invoiceStatusBadge, adjustmentStatusBadge, paymentAttemptBadge, formatCommercialMoney, formatBusinessDate, formatBusinessDateTime,
    useRoute: () => ({ params: { id: 'inv1' }, query: {} }), useVendorContext: () => ({ can: () => true }), useCopyLink: () => ({ copy: vi.fn(), outcomeFor: () => null }),
    useVendorSubscriptions: () => api,
  })
  mounted.push(page)
  const reload = () => (page.asyncData[0]!.refresh as () => Promise<void>)()
  return { page, api, state, reload }
}
const shown = async (page: Awaited<ReturnType<typeof mountPage>>, testid: string) => (await page.rendered()).captured.some(entry => entry.props['data-testid'] === testid)

describe('a block that disappears takes its draft with it, and leaves its refusal', () => {
  it('sales records a transfer while finance has the confirmation form filled: the form closes, the draft is not dirty, and it does not come back', async () => {
    const { page, state, reload } = await mountInvoice({ ...base, status: 'issued' })
    page.state.openTransfer(); page.state.transferReference.value = 'MINE-123'
    expect(page.state.dirty.value).toBe(true)
    state.current = { ...base, status: 'issued', transfer_review: review({ activated: false }) }
    await reload()
    expect(page.state.showConfirmTransfer.value).toBe(false)
    expect(page.state.transferOpen.value).toBe(false)
    expect(page.state.dirty.value).toBe(false)
    // If the review is rejected later the block returns closed, not with the old draft.
    state.current = { ...base, status: 'issued', transfer_review: review({ activated: false, state: 'rejected' }) }
    await reload()
    expect(page.state.showConfirmTransfer.value).toBe(true)
    expect(page.state.transferOpen.value).toBe(false)
    expect(page.state.dirty.value).toBe(false)
  })

  it('the same for sales\' own recording form: a filled receipt form closes when a review begins', async () => {
    const { page, state, reload } = await mountInvoice({ ...base, status: 'issued' })
    page.state.openRecord(); page.state.recordReference.value = 'REF-9'
    expect(page.state.dirty.value).toBe(true)
    state.current = { ...base, status: 'issued', transfer_review: review({ activated: false }) }
    await reload()
    expect(page.state.recordOpen.value).toBe(false)
    expect(page.state.dirty.value).toBe(false)
  })

  it('two reviewers: the one who loses the race sees the refusal, with the form closed and the page showing the winner\'s decision', async () => {
    const { page, api, state } = await mountInvoice({ ...base, status: 'paid', transfer_review: review() })
    expect(page.state.reviewAccess.value.kind).toBe('available')
    page.state.openReview('approve')
    api.reviewTransfer.mockImplementation(async () => { state.current = { ...base, status: 'paid', transfer_review: review({ state: 'approved', reviewed_by: 'account:7' }) }; throw refuse('transfer_not_pending_review') })
    await page.state.reviewTransfer()
    expect(page.state.reviewFailure.value).toBe('vendor.pricing.errors.transfer_not_pending_review')
    expect(page.state.reviewMode.value).toBeNull()
    expect(page.state.reviewAccess.value.kind).toBe('hidden')
    // The refusal is outside the review block, so it is still on screen though the block no longer offers a decision.
    expect(await shown(page, 'transfer-review-failure')).toBe(true)
    expect(await shown(page, 'approve-transfer-action')).toBe(false)
  })

  it('a refused recording under a review that began meanwhile still says why, with its block gone', async () => {
    const { page, state, reload } = await mountInvoice({ ...base, status: 'issued' })
    page.state.recordFailure.value = 'vendor.pricing.errors.transfer_review_pending'
    state.current = { ...base, status: 'issued', transfer_review: review({ activated: false }) }
    await reload()
    expect(page.state.showRecordTransfer.value).toBe(false)
    expect(await shown(page, 'record-transfer-failure')).toBe(true)
  })

  it('a held transfer (not activated) is rejected: the held consequence is what finance read, and the result names the date', async () => {
    const { page, api } = await mountInvoice({ ...base, status: 'issued', transfer_review: review({ activated: false }) })
    expect(page.state.reviewAccess.value.kind).toBe('available')
    page.state.openReview('reject')
    expect(page.state.rejectConsequenceKey.value).toBe('vendor.invoices.transferReview.reject.consequence.held')
    page.state.reviewReason.value = 'not_received'
    api.reviewTransfer.mockResolvedValue({ invoice_id: 'inv1', decision: 'reject', replacement_invoice_id: null, due_at: '2026-12-22T09:00:00.000Z' })
    await page.state.reviewTransfer()
    expect(api.reviewTransfer).toHaveBeenCalledWith('inv1', { decision: 'reject', reason_code: 'not_received' })
    expect(page.state.reviewDone.value).toBe('vendor.invoices.transferReview.reject.done')
    expect(page.state.reviewFailure.value).toBeUndefined()
  })
})

it('sends one review while pending and keeps the rejected draft after a transient refusal', async () => {
  const { page, api } = await mountInvoice({ ...base, status: 'issued', transfer_review: review({ activated: false }) })
  let reject!: (error: Error) => void
  api.reviewTransfer.mockImplementation(() => new Promise((_resolve, fail) => { reject = fail }))
  page.state.openReview('reject'); page.state.reviewReason.value = 'not_received'
  const first = page.state.reviewTransfer()
  await page.state.reviewTransfer()
  expect(api.reviewTransfer).toHaveBeenCalledTimes(1)
  reject(new Error('temporarily unavailable')); await first
  expect(page.state.reviewMode.value).toBe('reject')
  expect(page.state.reviewReason.value).toBe('not_received')
  expect(page.state.reviewBusy.value).toBe(false)
})
