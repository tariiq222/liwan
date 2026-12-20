import type { StatusBadgeEntry } from '@liwan/ui/app/utils/statusBadge'
import { daysBetween, riyadhDate, subscriptionDisplayState, type Adjustment, type BankTransferClaim, type Invoice, type InvoiceLine, type Money, type Order, type RefundRecheck, type SignupAcceptance, type StuckRefund, type SubscriptionDisplayState, type SubscriptionView, type TransferReviewView, type VoidBlock, type UsageMetric } from '@liwan/commercial-contracts'
import { commercialErrorKey, commercialFailure, minorToInput, normalizeDigits, parseVendorMoneyInput } from './vendorCommercial'
import type { OwnerOnlyAccess } from './ownerOnly'
import { formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { humanizeId } from '@liwan/ui/app/utils/humanizeId'
import { invoiceLineQuantities, type InvoiceLineView } from '@liwan/commercial-ui/app/utils/invoiceLines'

export { subscriptionDisplayState }
export type VendorCustomer = { id: string; name: string; tenant_id: string | null; admin_login: string | null; commercial_setup_required: boolean; signup_acceptance: SignupAcceptance | null; subscription: SubscriptionView | null }
export type VendorCustomerList = { items: VendorCustomer[]; total: number }
/** Vendor invoice views carry the customer's name (joined server-side); the customer-facing invoice contract does not. */
/** Whether the owner may still refund this invoice's payment (only the customer's first payment, inside the window), and
 * whether recording its pending refund ends the subscription. */
export type VendorRefundability = { refundable: boolean; first_payment: boolean; until: string | null; window_days: number; locks_subscription: boolean }
/** The refund the system makes through the payment provider for a note the vendor requested; the server sets it only for a card payment. `stuck` is set only while the refund row holds a mark (`refunded_recording`, `provider_unverified`): what the operator needs and the actions the server allows. */
export type VendorAutomaticRefund = { state: 'in_progress' | 'refunded_recording' | 'provider_unverified' | 'done' | 'failed'; reason: string | null; stuck: StuckRefund | null }
/** A credit note with what the server allows: `manual_record_allowed` is true only with no automatic refund, or one that failed with no money returned. */
export type VendorAdjustment = Adjustment & { automatic_refund: VendorAutomaticRefund | null; manual_record_allowed: boolean }
/** `voidable`: the unpaid renewal invoice can be voided now; `void_block`: why it cannot, when the action applies but is blocked (null with `voidable` false means it does not apply). */
export type VendorInvoice = Invoice & { customer_name: string; adjustments: VendorAdjustment[]; bank_transfer_claim: BankTransferClaim | null; transfer_review: TransferReviewView | null; refund: VendorRefundability; voidable: boolean; void_block: VoidBlock | null }
/** What a stuck automatic refund action answers: the invoice as it stands now, and the provider's figures when the action read them. */
export type StuckRefundResult = { invoice: VendorInvoice; provider: RefundRecheck | null }
export type VendorInvoiceList = { items: VendorInvoice[]; total: number; summary: { outstanding: Money[] } }

// ---- Filters (URL-backed) ----
export const INVOICE_STATUS_FILTERS = ['all', 'draft', 'issued', 'paid', 'void', 'credit_pending'] as const
export type InvoiceStatusFilter = (typeof INVOICE_STATUS_FILTERS)[number]
export const isInvoiceStatusFilter = (v: unknown): v is InvoiceStatusFilter => typeof v === 'string' && (INVOICE_STATUS_FILTERS as readonly string[]).includes(v)

export function invoiceListQuery(p: { customerId?: string; status?: string; page: number; pageSize: number }) {
  return { customer_id: p.customerId || undefined, status: p.status && p.status !== 'all' ? p.status : undefined, limit: p.pageSize, offset: (p.page - 1) * p.pageSize }
}

// ---- Display states ----
export const displayStateColor = (s: SubscriptionDisplayState) => ({ awaiting_payment: 'warning', activating: 'info', active: 'success', failed: 'error', inactive: 'neutral' } as const)[s]
export function customerDisplayState(c: Pick<VendorCustomer, 'subscription'>): SubscriptionDisplayState | null {
  return c.subscription ? subscriptionDisplayState(c.subscription) : null
}
/** Applied vs pending target, stated honestly: a target never reads as applied. */
export type TargetStatus = 'none' | 'applied_only' | 'target_pending' | 'target_failed' | 'target_unapplied'
export function targetStatus(view: Pick<SubscriptionView, 'applied' | 'target' | 'pending_order'>): TargetStatus {
  const o = view.pending_order
  if (o && (o.fulfillment_state === 'failed' || o.fulfillment_state === 'needs_intervention')) return 'target_failed'
  if (o) return 'target_pending'
  if (view.target && view.target.id !== view.applied?.id) return 'target_unapplied'
  return view.applied ? 'applied_only' : 'none'
}
export const orderBadgeColor = (o: Pick<Order, 'payment_state' | 'fulfillment_state'>) => {
  if (o.fulfillment_state === 'failed' || o.fulfillment_state === 'needs_intervention' || o.payment_state === 'refund_pending') return 'error' as const
  if (o.fulfillment_state === 'applied') return 'success' as const
  if (o.payment_state === 'awaiting_payment') return 'warning' as const
  return 'info' as const
}

const ORDER_TONE = { error: 'destructive', success: 'success', warning: 'warning', info: 'info' } as const

/** The payment badge's colour reads both states (orderBadgeColor); its label is the payment state. */
export function orderPaymentBadge(order: Pick<Order, 'payment_state' | 'fulfillment_state'>): StatusBadgeEntry {
  return { tone: ORDER_TONE[orderBadgeColor(order)], labelKey: `vendor.customers.payment.${order.payment_state}` }
}

export function orderFulfillmentBadge(order: Pick<Order, 'fulfillment_state'>): StatusBadgeEntry {
  return { tone: 'neutral', labelKey: `vendor.customers.fulfillment.${order.fulfillment_state}` }
}

// ---- Branches / usage ----
// ---- Customer glance: renewal countdown and stalled activation, matching the control plane's 24-hour threshold ----
export const STALLED_HOURS = 24
/** Whole calendar days from today to `isoDate`, both read in Riyadh time (the business day the control plane renews on). */
export function daysUntilDate(isoDate: string, now: Date): number {
  return daysBetween(riyadhDate(now), isoDate)
}
export function isStalled(order: Order | null, now: Date): boolean {
  if (!order) return false
  if (order.fulfillment_state === 'failed' || order.fulfillment_state === 'needs_intervention') return true
  if (order.fulfillment_state === 'queued' || order.fulfillment_state === 'applying') {
    const created = Date.parse(order.created_at)
    return Number.isFinite(created) && now.getTime() - created > STALLED_HOURS * 3_600_000
  }
  return false
}

export function branchSummaryText(s: { free_extra_used: number; free_extra_allowed: number; paid: number; limit: number | null }) {
  return { hq: 1, freeUsed: s.free_extra_used, freeAllowed: s.free_extra_allowed, paid: s.paid, limit: s.limit }
}
/** Unavailable usage is shown as unavailable, never as 0. */
export function usageDisplay(m: Pick<UsageMetric, 'used' | 'limit'>): { available: boolean; used: number | null; limit: number | null; ratio: number | null } {
  if (m.used === null) return { available: false, used: null, limit: m.limit, ratio: null }
  return { available: true, used: m.used, limit: m.limit, ratio: m.limit && m.limit > 0 ? Math.min(1, m.used / m.limit) : null }
}
/** A usage row's label: its limit key's translation, else its unit's, else a readable id. */
export function usageMetricLabel(metric: Pick<UsageMetric, 'key' | 'unit'>, t: (key: string) => string, te: (key: string) => boolean): string {
  const byKey = `vendor.customers.usage.keys.${metric.key.replace(/\./g, '_')}`
  if (te(byKey)) return t(byKey)
  const byUnit = `vendor.customers.usage.units.${metric.unit}`
  if (te(byUnit)) return t(byUnit)
  return humanizeId(metric.key)
}

// ---- Invoices ----
export const invoiceStatusColor = (s: Invoice['status']) => ({ draft: 'neutral', issued: 'info', paid: 'success', void: 'neutral', credit_pending: 'warning' } as const)[s]
export function lineQuantities(line: Pick<InvoiceLine, 'quantity' | 'free_quantity'>): { free: number | null; paid: number } {
  return invoiceLineQuantities(line)
}
/** The vendor invoice table: kind badge, free / paid / unit / period cells and the amount. */
export function vendorInvoiceLineViews(lines: Invoice['lines'], t: (key: string) => string, locale: string): InvoiceLineView[] {
  return lines.map((line) => {
    const q = lineQuantities(line)
    return {
      id: line.key,
      description: line.description,
      kind: { label: t(`vendor.invoices.lineKind.${line.kind}`), tone: 'neutral' },
      cells: [
        { key: 'free', label: t('vendor.invoices.line.free'), value: q.free === null ? t('app.notAvailable') : String(q.free) },
        { key: 'paid', label: t('vendor.invoices.line.paid'), value: String(q.paid) },
        { key: 'unit', label: t('vendor.invoices.line.unit'), value: formatCommercialMoney(line.unit_amount, locale) },
        { key: 'period', label: t('vendor.invoices.line.period'), value: `${line.period_start} → ${line.period_end}` },
      ],
      amount: formatCommercialMoney(line.amount, locale),
    }
  })
}

/** A refund reason (recording a refund or requesting one) is bounded like the server's contract. */
export const validRefundReason = (reason: string) => reason.trim().length >= 3 && reason.trim().length <= 1000
/** Recording a refund: the reference and reason are required and bounded like the server's contract. */
export const validRefundDraft = (d: { reference: string; reason: string }) =>
  d.reference.trim().length >= 3 && d.reference.trim().length <= 200 && validRefundReason(d.reason)

export type RefundRequestBlock = 'alreadyRequested' | 'notFirstPayment'
/**
 * Why the vendor cannot ask for this paid invoice's refund now, or null when they can. The customer's first payment can be asked for
 * after the window closed as of today, because the request may have reached the vendor inside it: the server judges the window on the
 * day the customer asked (`requested_on`). A vendor credit note that is not void means the request was already made, or already
 * recorded, and the server refuses a second one. A system note never blocks it.
 */
export function refundRequestBlock(invoice: Pick<VendorInvoice, 'refund'> & { adjustments: Adjustment[] }): RefundRequestBlock | null {
  if (invoice.adjustments.some(note => note.origin === 'vendor' && note.kind === 'credit_note' && note.status !== 'void')) return 'alreadyRequested'
  return invoice.refund.first_payment ? null : 'notFirstPayment'
}
/** The latest day the customer's request can carry: today on the Riyadh calendar. The earliest is the day the payment was made. */
export const refundRequestDays = (paidAt: string | null, now: Date = new Date()): { min: string | null; max: string } => ({ min: paidAt ? riyadhDate(paidAt) : null, max: riyadhDate(now) })
/**
 * Whether the invoice is refunded through the AI top-up route instead of the general refund request: a paid invoice that bought
 * only an AI top-up (tax aside), whose payment is NOT the customer's first (the general refund refuses those) and is still inside
 * the window, with no credit note of any kind yet. Whether the units are unused is the operator's statement, judged by the server.
 * `first_payment` is false here by definition, so this and a refundable invoice (always a first payment) never both hold.
 */
export function aiTopupRefundable(invoice: Pick<VendorInvoice, 'status' | 'order_id' | 'lines' | 'refund'> & { adjustments: Adjustment[] }, now: Date = new Date()): boolean {
  if (invoice.status !== 'paid' || !invoice.order_id || invoice.refund.first_payment || !invoice.refund.until) return false
  if (!invoiceHasAiTopup(invoice) || invoice.lines.some(line => line.kind !== 'ai_topup' && line.kind !== 'tax' && line.amount.minor > 0)) return false
  if (invoice.adjustments.some(note => note.kind === 'credit_note' && note.status !== 'void')) return false
  return now.getTime() <= Date.parse(invoice.refund.until)
}
/** An invoice whose order carries an AI top-up: the control plane then needs the units already spent before it opens the refund. */
export const invoiceHasAiTopup = (invoice: Pick<VendorInvoice, 'lines'>) => invoice.lines.some(line => line.kind === 'ai_topup')
/** AI units already spent, as the operator read them in the tenant: a non-negative whole number (Arabic-Indic digits included), bounded like the control plane's `units_used`. */
export function parseUnitsUsed(text: string): number | null {
  const digits = normalizeDigits(text).trim()
  if (!/^\d+$/.test(digits)) return null
  const units = Number(digits)
  return Number.isSafeInteger(units) ? units : null
}
export function refundErrorKey(cause: unknown): string {
  const code = commercialFailure(cause).code
  // The release-1 window rules have their own words: the vendor needs to know which one stopped the refund.
  return ['credit_note_not_pending', 'refund_reference_in_use', 'refund_window_closed', 'refund_not_first_payment', 'units_used_required', 'ai_topup_used', 'refund_request_date_invalid', 'fulfillment_pending', 'refund_in_progress', 'ai_topup_refund_mixed_order',
    'refund_not_stuck', 'provider_status_unverified', 'provider_refund_unavailable', 'provider_refund_amount_unverified', 'provider_refund_partial', 'refund_attempt_too_recent', 'refund_attempt_unavailable',
    'refund_over_credit', 'refund_not_duplicate', 'refund_note_unavailable'].includes(code)
    ? `vendor.invoices.refund.errors.${code}` : commercialErrorKey(cause)
}

// ---- Void of an unpaid renewal invoice ----
export type VoidAction = { kind: 'hidden' } | { kind: 'available' } | { kind: 'blocked'; block: VoidBlock } | { kind: 'ownerOnly' }
/**
 * What the invoice page shows for voiding an unpaid renewal invoice. The server decides whether it applies (`voidable`, `void_block`);
 * the page adds only who may ask (both grants the route needs; an account holding one of them is told the platform owner voids) and that it never sits beside a refund: an invoice with a refund note
 * has had money move, so voiding it is not offered. A paid invoice is refunded, never voided, so the two actions cover different statuses.
 */
export function voidAction(invoice: Pick<VendorInvoice, 'status' | 'kind' | 'voidable' | 'void_block'> & { adjustments: Pick<Adjustment, 'status'>[] }, access: OwnerOnlyAccess): VoidAction {
  if (access === 'none' || invoice.status !== 'issued' || invoice.kind !== 'renewal' || invoice.adjustments.some(note => note.status !== 'void')) return { kind: 'hidden' }
  if (!invoice.void_block && !invoice.voidable) return { kind: 'hidden' }
  if (access === 'partial') return { kind: 'ownerOnly' }
  return invoice.void_block ? { kind: 'blocked', block: invoice.void_block } : { kind: 'available' }
}
/** The vendor chooses what happens to the subscription and states why; the reason is bounded like the server's contract. */
export const validVoidDraft = (d: { outcome: string; reason: string }) => (d.outcome === 'end' || d.outcome === 'rebill') && validRefundReason(d.reason)
const VOID_REASON_CODES = ['invoice_not_voidable', 'payment_reconciliation_required', 'transfer_claimed', 'renewal_in_progress', 'tenant_retiring', 'subscription_suspended', 'subscription_change_pending', 'invoice_void_retry']
/** The sentence for a block the invoice view carries or a refusal the void route answers: both say what the vendor does next. */
export const voidReasonKey = (code: string) => `vendor.invoices.void.reason.${code}`
export function voidErrorKey(cause: unknown): string {
  const code = commercialFailure(cause).code
  return VOID_REASON_CODES.includes(code) ? voidReasonKey(code) : commercialErrorKey(cause)
}

// ---- Bank transfer form ----
/** The form opens on the invoice total, today's date in Riyadh (the calendar of the bank statement, never the UTC day) and an empty reference: the vendor types the date and reference from the bank statement, never from what the customer claimed. */
export function transferFormDefaults(total: Money, now: Date = new Date()): { amount: string; valueDate: string; reference: string } {
  return { amount: minorToInput(total.minor, total.exponent), valueDate: riyadhDate(now), reference: '' }
}
export type TransferAmount = { minor: number } | { issue: 'invalid' | 'decimals' }
/** The amount in riyals as typed (Arabic-Indic digits included) → minor units. More decimals than the currency has is refused, never rounded. */
export function parseTransferAmount(text: string, exponent: number): TransferAmount {
  const match = /^(\d+)(?:\.(\d*))?$/.exec(normalizeDigits(text))
  if (!match) return { issue: 'invalid' }
  if ((match[2] ?? '').length > exponent) return { issue: 'decimals' }
  const minor = parseVendorMoneyInput(text, exponent)
  return minor === null ? { issue: 'invalid' } : { minor }
}

// ---- Errors: routes may not exist yet ----
export function isNotAvailable(cause: unknown): boolean {
  const e = cause as { status?: number; statusCode?: number; response?: { status?: number } } | null
  const status = e?.status ?? e?.statusCode ?? e?.response?.status
  return status === 404 || status === 501
}

/** Returns to the customer list, keeping only whitelisted filters. */
export function customersReturnTo(value: unknown): string {
  if (typeof value !== 'string' || !value.startsWith('/customers')) return '/customers'
  try { const u = new URL(value, 'http://liwan.local'); return u.pathname.replace(/\/$/, '') === '/customers' ? `${u.pathname}${u.search}` : '/customers' } catch { return '/customers' }
}
/** A draft has no number and is never printed; every other invoice has the document the customer prints. */
export const invoicePrintable = (invoice: { status: string; number: string | null }): boolean => invoice.status !== 'draft' && invoice.number !== null

/** An invoice goes back to the invoice list or to the customer it was opened from (its invoices tab), never to another page or origin. */
export function invoicesReturnTo(value: unknown): string {
  return safeReturnTo(value, '/invoices', ['/invoices', '/customers'])
}

/**
 * The trial end the control plane sets when time is added: the days count from the current end, or from now when the trial is already over
 * (`extendTrial`, apps/control-plane trial.ts). The console shows it before the operator confirms; the server is the one that sets it.
 */
export function trialEndAfter(currentEnd: string | null, days: number, now: Date = new Date()): string | null {
  if (!Number.isInteger(days) || days < 1) return null
  const from = Math.max(currentEnd ? Date.parse(currentEnd) : 0, now.getTime())
  return Number.isFinite(from) ? new Date(from + days * 86_400_000).toISOString() : null
}

/** Whether giving trial time starts a trial again (the workspace is read-only or cancelled) rather than adding days to a running one. */
export const reopensTrial = (sub: Pick<SubscriptionView, 'state' | 'trial_reopenable'>): boolean => sub.state !== 'trialing' && sub.trial_reopenable === true

/**
 * What ending a subscription now voids: every unpaid (issued) invoice, their total, and the one for a period the customer already used when
 * there is such a one, which the operator must read plainly before confirming. That is the replacement of a transfer finance rejected after it
 * had opened the account: the customer still has what that payment delivered, so the invoice is a debt, not a bill for something ahead.
 */
export function cancelNowVoids(invoices: readonly (Pick<Invoice, 'id' | 'status' | 'total' | 'period_start' | 'period_end'> & { transfer_review?: Pick<TransferReviewView, 'state' | 'activated' | 'replacement_invoice_id'> | null })[]) {
  const unpaid = invoices.filter(invoice => invoice.status === 'issued')
  const replacements = new Set(invoices.flatMap(invoice => (invoice.transfer_review?.state === 'rejected' && invoice.transfer_review.activated && invoice.transfer_review.replacement_invoice_id ? [invoice.transfer_review.replacement_invoice_id] : [])))
  const used = unpaid.find(invoice => replacements.has(invoice.id)) ?? null
  const first = unpaid[0]
  return {
    count: unpaid.length,
    total: first ? { ...first.total, minor: unpaid.reduce((sum, invoice) => sum + invoice.total.minor, 0) } : null,
    used: used ? { period_start: used.period_start, period_end: used.period_end, total: used.total } : null,
  }
}

/** Cancellation errors remain actionable without displaying provider internals. */
export function cancellationErrorKey(cause: unknown): string {
  const code = commercialFailure(cause).code
  return ['order_not_cancellable', 'payment_reconciliation_required', 'provider_mismatch', 'reason_required'].includes(code)
    ? `vendor.customers.cancelOrder.errors.${code}` : commercialErrorKey(cause)
}

/** Renewal cancellation errors name the rule that refused them; anything else falls back to the shared message. */
export function renewalErrorKey(cause: unknown): string {
  const code = commercialFailure(cause).code
  return ['nothing_to_cancel', 'subscription_past_due', 'subscription_suspended', 'subscription_cancelled', 'subscription_change_pending', 'cancel_trial_unsupported', 'cancel_already_effective', 'used_period_unpaid'].includes(code)
    ? `vendor.customers.renewalCancel.errors.${code}` : commercialErrorKey(cause)
}

/** Removing the card or stopping automatic renewal: a card the provider could not delete stays on file, and a mismatched provider is refused; anything else falls back to the shared message. */
export function cardActionErrorKey(cause: unknown): string {
  const code = commercialFailure(cause).code
  return ['provider_unavailable', 'provider_mismatch'].includes(code) ? `vendor.customers.cardActions.errors.${code}` : commercialErrorKey(cause)
}

/** What changing the address on record did. */
export type AdminLoginChange = { admin_login: string; previous_admin_login: string | null; deletion_code_invalidated: boolean }
/** What a change would meet, without making it: other customers that already hold the address (nothing forbids it, but "find my workspace" lists all their workspaces to that mailbox). */
export type AdminLoginPreview = { other_customers_with_address: number }

/** Changing the address on record is refused for the same address, a customer with no workspace or a workspace nobody has activated; anything else falls back to the shared message. */
export function adminLoginErrorKey(cause: unknown): string {
  const code = commercialFailure(cause).code
  return ['admin_login_unchanged', 'no_workspace', 'workspace_not_activated'].includes(code) ? `vendor.customers.adminLogin.errors.${code}` : commercialErrorKey(cause)
}

/** Withdrawing a deletion request is refused once the deletion passed its point of no return; anything else falls back to the shared message. */
export function deletionErrorKey(cause: unknown): string {
  return commercialFailure(cause).code === 'deletion_in_progress' ? 'vendor.customers.deletion.errors.deletion_in_progress' : commercialErrorKey(cause)
}
