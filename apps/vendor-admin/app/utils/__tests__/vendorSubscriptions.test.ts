import { describe, expect, it } from 'vitest'
import type { Adjustment, Invoice, Order, SubscriptionView } from '@liwan/commercial-contracts'
import {
  customersReturnTo, invoicePrintable, invoicesReturnTo, daysUntilDate, invoiceListQuery, isNotAvailable, isStalled, targetStatus, usageDisplay, usageMetricLabel, lineQuantities, vendorInvoiceLineViews, parseTransferAmount, refundRequestBlock, trialEndAfter, reopensTrial, cancelNowVoids, voidAction, voidErrorKey, voidReasonKey, validVoidDraft, transferFormDefaults, validRefundDraft, validRefundReason,
  type VendorCustomer, type VendorInvoice, adminLoginErrorKey, cardActionErrorKey, deletionErrorKey,
} from '../vendorSubscriptions'
import { formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { sar } from '../vendorCommercial'

const now = new Date('2026-10-10T00:00:00Z')
const order = (o: Partial<Order> = {}) => ({ id: 'o', payment_state: 'paid', fulfillment_state: 'applying', created_at: '2026-10-10T00:00:00Z', ...o }) as Order
const sub = (o: Partial<SubscriptionView> = {}) => ({ id: 's', state: 'active', current_period: { start: '2026-09-20', end: '2026-10-20' }, applied: { id: 'r1', cadence: { unit: 'month', count: 1 }, plan_revision_id: 'p', bundle_revision_ids: [], extra_branch_count: 1, entitlement: { features: { 'users.limit': 10, 'storage.limit_mb': 10240 } } }, target: null, pending_order: null, revision: 2, renewal_at: '2026-10-20', ...o }) as unknown as SubscriptionView
const cust = (s: SubscriptionView | null, setup = false): VendorCustomer => ({ id: 'c', name: 'n', tenant_id: null, admin_login: null, commercial_setup_required: setup, signup_acceptance: null, subscription: s })

describe('queries', () => {
  it('maps invoice filters and paging, dropping "all"', () => {
    expect(invoiceListQuery({ customerId: 'c', status: 'paid', page: 1, pageSize: 25 })).toEqual({ customer_id: 'c', status: 'paid', limit: 25, offset: 0 })
  })
  it('keeps return links inside the customers list', () => {
    expect(customersReturnTo('/customers?q=a&page=2')).toBe('/customers?q=a&page=2')
    expect(customersReturnTo('https://evil.test')).toBe('/customers')
    expect(customersReturnTo('/customers/x')).toBe('/customers')
  })
  it('returns an invoice to the invoice list or to the customer it was opened from, never elsewhere', () => {
    expect(invoicesReturnTo('/invoices?status=paid')).toBe('/invoices?status=paid')
    expect(invoicesReturnTo('/customers/c1?tab=invoices')).toBe('/customers/c1?tab=invoices')
    expect(invoicesReturnTo(undefined)).toBe('/invoices')
    for (const hostile of ['https://evil.test', '//evil.test/customers/c1', '/\\evil.test', '/customersevil', '/customers/../team', '/team']) expect(invoicesReturnTo(hostile), hostile).toBe('/invoices')
  })
})
describe('targetStatus', () => {
  it('never reports a pending target as applied', () => {
    expect(targetStatus(sub({ pending_order: order({ payment_state: 'awaiting_payment', fulfillment_state: 'not_started' }) }))).toBe('target_pending')
    expect(targetStatus(sub({ pending_order: order({ fulfillment_state: 'needs_intervention' }) }))).toBe('target_failed')
    expect(targetStatus(sub())).toBe('applied_only')
    expect(targetStatus(sub({ applied: null }))).toBe('none')
  })
})
describe('usage and invoices', () => {
  it('never turns unavailable usage into zero', () => {
    expect(usageDisplay({ used: null, limit: 5 })).toMatchObject({ available: false, used: null, ratio: null })
    expect(usageDisplay({ used: 0, limit: 5 })).toMatchObject({ available: true, used: 0, ratio: 0 })
    expect(usageDisplay({ used: 9, limit: 5 }).ratio).toBe(1)
  })
  it('splits free and paid quantities', () => {
    expect(lineQuantities({ quantity: 2, free_quantity: 1 })).toEqual({ free: 1, paid: 2 })
    expect(lineQuantities({ quantity: 2 })).toEqual({ free: null, paid: 2 })
  })
})
describe('isNotAvailable', () => {
  it('detects 404 and 501 only', () => {
    expect(isNotAvailable({ status: 404 })).toBe(true); expect(isNotAvailable({ statusCode: 501 })).toBe(true); expect(isNotAvailable({ status: 500 })).toBe(false); expect(isNotAvailable(null)).toBe(false)
  })
})

describe('vendorInvoiceLineViews', () => {
  const t = (key: string) => `t:${key}`
  const line = { key: 'l1', kind: 'branch', timing: 'now', description: 'Branches', quantity: 3, free_quantity: 1,
    unit_amount: sar(10000), amount: sar(30000), period_start: '2026-10-01', period_end: '2026-10-31', source_revision_id: 'r' } as Invoice['lines'][number]

  it('keeps the vendor table columns and quantities, with money formatted', () => {
    const [view] = vendorInvoiceLineViews([line], t, 'en')
    expect(view!.id).toBe('l1')
    expect(view!.kind).toEqual({ label: 't:vendor.invoices.lineKind.branch', tone: 'neutral' })
    expect(view!.cells.map(c => [c.key, c.value])).toEqual([
      ['free', '1'], ['paid', '3'], ['unit', formatCommercialMoney(sar(10000), 'en')], ['period', '2026-10-01 → 2026-10-31'],
    ])
    expect(view!.cells.map(c => c.label)).toEqual(['t:vendor.invoices.line.free', 't:vendor.invoices.line.paid', 't:vendor.invoices.line.unit', 't:vendor.invoices.line.period'])
    expect(view!.amount).toBe(formatCommercialMoney(sar(30000), 'en'))
  })

  it('shows not-available, never 0, when a line has no free quantity', () => {
    const [view] = vendorInvoiceLineViews([{ ...line, free_quantity: undefined }], t, 'en')
    expect(view!.cells[0]!.value).toBe('t:app.notAvailable')
  })
})

describe('usageMetricLabel', () => {
  const messages: Record<string, string> = {
    'vendor.customers.usage.keys.users_limit': 'Users',
    'vendor.customers.usage.units.count': 'Usage',
  }
  const t = (key: string) => messages[key] ?? key
  const te = (key: string) => key in messages

  it('prefers the limit key, then the unit, then a readable id', () => {
    expect(usageMetricLabel({ key: 'users.limit', unit: 'count' }, t, te)).toBe('Users')
    expect(usageMetricLabel({ key: 'other.limit', unit: 'count' }, t, te)).toBe('Usage')
    expect(usageMetricLabel({ key: 'other.limit', unit: 'users' }, t, te)).toBe('Other limit')
  })
})

describe('customer glance helpers', () => {
  const now = new Date('2026-10-16T10:00:00Z')
  const order = (o: Partial<Order>) => ({ fulfillment_state: 'queued', created_at: '2026-10-16T09:00:00Z', ...o }) as Order
  it('counts calendar days to a date', () => {
    expect(daysUntilDate('2026-10-20', now)).toBe(4)
    expect(daysUntilDate('2026-10-16', now)).toBe(0)
  })
  it('counts from today in Riyadh, which is already tomorrow between 21:00 and 24:00 UTC', () => {
    expect(daysUntilDate('2026-11-25', new Date('2026-11-22T22:30:00Z'))).toBe(2)
    expect(daysUntilDate('2026-11-25', new Date('2026-11-22T20:59:00Z'))).toBe(3)
    expect(daysUntilDate('2026-11-23', new Date('2026-11-22T21:00:00Z'))).toBe(0)
  })
  it('flags failed orders and queued ones older than a day', () => {
    expect(isStalled(order({ fulfillment_state: 'failed' }), now)).toBe(true)
    expect(isStalled(order({ created_at: '2026-10-14T00:00:00Z' }), now)).toBe(true)
    expect(isStalled(order({}), now)).toBe(false)
    expect(isStalled(null, now)).toBe(false)
  })
})

describe('refund request', () => {
  const note = (o: Partial<Adjustment> = {}) => ({ id: 'n', kind: 'credit_note', origin: 'vendor', status: 'pending', ...o }) as Adjustment
  it('is open for any paid invoice with no vendor note yet: the staff refund knows no window and no first payment', () => {
    expect(refundRequestBlock({ adjustments: [] })).toBeNull()
    expect(refundRequestBlock({ adjustments: [note({ origin: 'system' })] })).toBeNull()
    expect(refundRequestBlock({ adjustments: [note({ status: 'void' })] })).toBeNull()
    expect(refundRequestBlock({ adjustments: [note({ kind: 'debit_note' })] })).toBeNull()
  })
  it('names the one reason it is closed: a vendor note already made', () => {
    expect(refundRequestBlock({ adjustments: [note()] })).toBe('alreadyRequested')
    expect(refundRequestBlock({ adjustments: [note({ status: 'refunded' })] })).toBe('alreadyRequested')
  })
  it('bounds the reason like the server: 3 to 1000 characters after trimming', () => {
    expect(validRefundReason('ab')).toBe(false); expect(validRefundReason('  ab  ')).toBe(false)
    expect(validRefundReason('abc')).toBe(true); expect(validRefundReason('x'.repeat(1000))).toBe(true); expect(validRefundReason('x'.repeat(1001))).toBe(false)
    expect(validRefundDraft({ reference: 'MOY-1', reason: 'done' })).toBe(true); expect(validRefundDraft({ reference: 'MO', reason: 'done' })).toBe(false)
  })
})

describe('void of an unpaid renewal invoice', () => {
  const invoice = (o: Record<string, unknown> = {}) => ({ status: 'issued', kind: 'renewal', voidable: true, void_block: null, adjustments: [], ...o }) as Parameters<typeof voidAction>[0]
  it('is available only on a voidable unpaid renewal invoice, for an operator who holds both grants', () => {
    expect(voidAction(invoice(), 'granted')).toEqual({ kind: 'available' })
    expect(voidAction(invoice(), 'none')).toEqual({ kind: 'hidden' })
  })
  it('tells an account holding only one of the two grants that the platform owner voids, where the action would apply', () => {
    expect(voidAction(invoice(), 'partial')).toEqual({ kind: 'ownerOnly' })
    expect(voidAction(invoice({ voidable: false, void_block: 'tenant_retiring' }), 'partial')).toEqual({ kind: 'ownerOnly' })
    expect(voidAction(invoice({ voidable: false }), 'partial')).toEqual({ kind: 'hidden' })
    expect(voidAction(invoice({ status: 'paid' }), 'partial')).toEqual({ kind: 'hidden' })
    expect(voidAction(invoice({ adjustments: [{ kind: 'credit_note', status: 'applied' }] }), 'partial')).toEqual({ kind: 'hidden' })
  })
  it('names the block the server gives when the invoice cannot be voided now', () => {
    for (const block of ['payment_reconciliation_required', 'transfer_claimed', 'renewal_in_progress', 'tenant_retiring'] as const)
      expect(voidAction(invoice({ voidable: false, void_block: block }), 'granted')).toEqual({ kind: 'blocked', block })
  })
  it('is hidden when the server says it does not apply, whatever the status of the invoice', () => {
    expect(voidAction(invoice({ voidable: false }), 'granted')).toEqual({ kind: 'hidden' })
    for (const status of ['draft', 'paid', 'void', 'credit_pending']) expect(voidAction(invoice({ status }), 'granted'), status).toEqual({ kind: 'hidden' })
    for (const kind of ['initial', 'change', 'adjustment']) expect(voidAction(invoice({ kind }), 'granted'), kind).toEqual({ kind: 'hidden' })
  })
  it('never sits beside a refund: an invoice with any refund note offers no void', () => {
    for (const status of ['pending', 'refunded', 'applied']) expect(voidAction(invoice({ adjustments: [{ kind: 'credit_note', status }] }), 'granted'), status).toEqual({ kind: 'hidden' })
    expect(voidAction(invoice({ adjustments: [{ kind: 'credit_note', status: 'void' }] }), 'granted')).toEqual({ kind: 'available' })
  })
  it('needs one of the two outcomes and a reason bounded like the server', () => {
    expect(validVoidDraft({ outcome: 'end', reason: ' Customer left ' })).toBe(true)
    expect(validVoidDraft({ outcome: 'rebill', reason: 'abc' })).toBe(true)
    for (const draft of [{ outcome: '', reason: 'Customer left' }, { outcome: 'waive', reason: 'Customer left' }, { outcome: 'end', reason: 'ab' }, { outcome: 'end', reason: ' a ' }, { outcome: 'end', reason: 'x'.repeat(1001) }])
      expect(validVoidDraft(draft), JSON.stringify(draft)).toBe(false)
  })
  it('words every block and refusal itself, and leaves other codes to the shared mapping', () => {
    for (const code of ['invoice_not_voidable', 'payment_reconciliation_required', 'transfer_claimed', 'renewal_in_progress', 'tenant_retiring', 'subscription_suspended', 'subscription_change_pending', 'invoice_void_retry']) {
      expect(voidReasonKey(code)).toBe(`vendor.invoices.void.reason.${code}`)
      expect(voidErrorKey({ statusCode: 409, data: { code } })).toBe(`vendor.invoices.void.reason.${code}`)
    }
    expect(voidErrorKey({ statusCode: 403, data: { code: 'step_up_required' } })).toBe('vendor.commercialErrors.step_up_required')
    expect(voidErrorKey({ statusCode: 500, data: { code: 'database exploded' } })).toBe('vendor.commercialErrors.generic')
  })
})

describe('invoicePrintable', () => {
  it('prints every invoice that has a number and never a draft', () => {
    expect(invoicePrintable({ status: 'issued', number: 'INV-1' })).toBe(true)
    expect(invoicePrintable({ status: 'void', number: 'INV-2' })).toBe(true)
    expect(invoicePrintable({ status: 'draft', number: null })).toBe(false)
    expect(invoicePrintable({ status: 'draft', number: 'INV-3' })).toBe(false)
    expect(invoicePrintable({ status: 'issued', number: null })).toBe(false)
  })
})

describe('trial time', () => {
  const NOW = new Date('2027-01-10T08:00:00Z')
  it('counts the days from the current end of a running trial, as the control plane does', () => {
    expect(trialEndAfter('2027-01-14T21:00:00.000Z', 7, NOW)).toBe('2027-01-21T21:00:00.000Z')
  })
  it('counts from now when the trial is over, or has no end', () => {
    expect(trialEndAfter('2027-01-01T21:00:00.000Z', 7, NOW)).toBe('2027-01-17T08:00:00.000Z')
    expect(trialEndAfter(null, 3, NOW)).toBe('2027-01-13T08:00:00.000Z')
  })
  it('gives no end for days the control plane refuses', () => {
    for (const days of [0, -1, 1.5, Number.NaN]) expect(trialEndAfter('2027-01-14T21:00:00.000Z', days, NOW), String(days)).toBeNull()
  })
  it('reopens a stopped or ended trial that never paid, and only extends a running one', () => {
    expect(reopensTrial({ state: 'trialing', trial_reopenable: false })).toBe(false)
    expect(reopensTrial({ state: 'suspended', trial_reopenable: true })).toBe(true)
    expect(reopensTrial({ state: 'cancelled', trial_reopenable: true })).toBe(true)
    expect(reopensTrial({ state: 'active', trial_reopenable: false })).toBe(false)
  })
})

describe('what ending a subscription now voids', () => {
  const money = (minor: number) => ({ currency: 'SAR', exponent: 2, minor })
  const invoice = (over: Record<string, unknown> = {}) => ({ id: 'i1', status: 'issued' as const, total: money(34500), period_start: '2027-02-15', period_end: '2027-03-15', ...over })
  it('totals the unpaid invoices only and names none when there is none', () => {
    expect(cancelNowVoids([invoice(), invoice({ id: 'i2', total: money(10000) }), invoice({ id: 'i3', status: 'paid' }), invoice({ id: 'i4', status: 'void' })])).toMatchObject({ count: 2, total: money(44500) })
    expect(cancelNowVoids([invoice({ status: 'paid' })])).toEqual({ count: 0, total: null, used: null })
    expect(cancelNowVoids([]).count).toBe(0)
  })
  it('points to the unpaid replacement of a transfer that opened the account and was then rejected, as a period the customer already used', () => {
    const rejected = invoice({ id: 'old', status: 'void', transfer_review: { state: 'rejected', activated: true, replacement_invoice_id: 'new' } })
    const replacement = invoice({ id: 'new', period_start: '2027-01-10', period_end: '2027-02-10' })
    expect(cancelNowVoids([rejected, replacement]).used).toEqual({ period_start: '2027-01-10', period_end: '2027-02-10', total: money(34500) })
    // An ordinary unpaid invoice, or a rejection that never opened the account, is not a used period.
    expect(cancelNowVoids([invoice()]).used).toBeNull()
    expect(cancelNowVoids([{ ...rejected, transfer_review: { state: 'rejected', activated: false, replacement_invoice_id: null } }, invoice({ id: 'new' })]).used).toBeNull()
  })
})
