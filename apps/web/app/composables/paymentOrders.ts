import { PaymentOrderStateFilterSchema, type Me, type PaymentOrderDetail, type PaymentOrderItem, type PaymentOrderStateFilter, type PaymentOrderStatus, type PaymentTransactionState } from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { hasFeature } from '../modules/registry'
import { canReach, mayDecide } from '../utils/accessPolicy'
import { parseMoneyInput } from '../utils/moneyInput'
import { queryPositiveInt, queryText } from '../utils/routeQuery'
import { errorKeyFor } from './paymentErrors'

export const PAYMENT_ORDER_PAGE_SIZE = 20

/** A flag of the list as the address and the server both write it. */
type FlagFilter = 'true' | 'false'

/** What the address of the orders list says: only the filters `GET /payments/orders` supports. */
export interface PaymentOrderFilters {
  refundDue: FlagFilter | null
  needsAttention: FlagFilter | null
  state: PaymentOrderStateFilter | null
  page: number
}

export interface PaymentOrderListParams {
  refund_due?: FlagFilter
  needs_attention?: FlagFilter
  state?: PaymentOrderStateFilter
  limit: number
  offset: number
}

function flagFilter(value: unknown): FlagFilter | null {
  const flag = queryText(value)
  return flag === 'true' || flag === 'false' ? flag : null
}

/** The list filters out of a route query (`refund_due`, `needs_attention`, `state`, `page`); anything the server would refuse is dropped. */
export function paymentOrderFiltersFromQuery(query: Record<string, unknown>): PaymentOrderFilters {
  const state = queryText(query.state)
  return {
    refundDue: flagFilter(query.refund_due),
    needsAttention: flagFilter(query.needs_attention),
    state: PaymentOrderStateFilterSchema.options.find(option => option === state) ?? null,
    page: queryPositiveInt(query.page) ?? 1,
  }
}

export function paymentOrderListParams(filters: PaymentOrderFilters): PaymentOrderListParams {
  return {
    ...(filters.refundDue ? { refund_due: filters.refundDue } : {}),
    ...(filters.needsAttention ? { needs_attention: filters.needsAttention } : {}),
    ...(filters.state ? { state: filters.state } : {}),
    limit: PAYMENT_ORDER_PAGE_SIZE,
    offset: (filters.page - 1) * PAYMENT_ORDER_PAGE_SIZE,
  }
}

/** The tones the inbox gives the same statuses, so one order reads alike on both screens. */
const ORDER_TONE: Record<PaymentOrderStatus, StatusTone> = {
  payable: 'warning', processing: 'info', under_review: 'info', paid: 'success', not_payable: 'neutral', cancelled: 'destructive',
}
/** A payment still on its way is neutral: no money has moved yet. */
const TRANSACTION_TONE: Record<PaymentTransactionState, StatusTone> = {
  draft: 'neutral', pending: 'neutral', authorized: 'neutral', done: 'success', cancel: 'neutral', error: 'destructive',
}

export interface PaymentBadge { tone: StatusTone; labelKey: string }

export function paymentOrderBadge(status: PaymentOrderStatus): PaymentBadge {
  return { tone: ORDER_TONE[status], labelKey: `payments.onlineOrders.status.${status}` }
}

export function paymentTransactionBadge(state: PaymentTransactionState): PaymentBadge {
  return { tone: TRANSACTION_TONE[state], labelKey: `payments.onlineOrders.transactionState.${state}` }
}

/** Who the server lets record a refund: a holder of `payments.refund`, never vendor support, while payments are writable. */
export function canRecordPaymentRefund(me: Me | null | undefined): boolean {
  return mayDecide(me) && canReach(me, 'payments.refund') && hasFeature(me, 'payments.enabled', true)
}

/** The refund form is offered on an order that has money to give back, to someone who may record it. */
export function canOfferPaymentRefund(me: Me | null | undefined, order: Pick<PaymentOrderItem, 'amount_to_refund'> | null | undefined): boolean {
  return !!order && order.amount_to_refund > 0 && canRecordPaymentRefund(me)
}

const REFUND_ERRORS = 'payments.onlineOrders.refund.errors'

/** The decimals of a currency code from the same `Intl` data `formatCurrency` shows amounts with; the order names no other source. */
function currencyDecimals(currency: string): number {
  return new Intl.NumberFormat('en-US', { style: 'currency', currency }).resolvedOptions().maximumFractionDigits ?? 2
}

export type PaymentRefundAmount = { ok: true; amount: number } | { ok: false; key: string }

/**
 * The amount a refund of `order` sends, or the locale key of what is wrong with the typed one. All that is due always goes as
 * the server's own number, never a computed one; a part is compared with it in the minor units of the order's currency.
 */
export function paymentRefundAmount(order: Pick<PaymentOrderDetail, 'amount_to_refund' | 'currency' | 'partial_refunds'>, input: string): PaymentRefundAmount {
  if (!order.partial_refunds) return { ok: true, amount: order.amount_to_refund }
  const decimals = currencyDecimals(order.currency)
  const typed = parseMoneyInput(input, decimals)
  if (!typed.ok) {
    const reason = typed.code === 'precision' ? 'amountPrecision' : typed.code === 'too_large' ? 'amountAboveDue' : 'amountInvalid'
    return { ok: false, key: `${REFUND_ERRORS}.${reason}` }
  }
  if (typed.minor === 0n) return { ok: false, key: `${REFUND_ERRORS}.amountInvalid` }
  const due = parseMoneyInput(order.amount_to_refund.toFixed(decimals), decimals)
  if (!due.ok || typed.minor > due.minor) return { ok: false, key: `${REFUND_ERRORS}.amountAboveDue` }
  return { ok: true, amount: typed.minor === due.minor ? order.amount_to_refund : typed.value }
}

/** Refusals the whole app words once, whatever was being saved. */
const SHARED_REFUSAL_KEYS: Readonly<Record<string, string>> = {
  feature_not_included: 'errors.codes.feature_not_included',
  tenant_read_only: 'errors.codes.tenant_read_only',
  request_context_changed: 'errors.codes.request_context_changed',
}
const REFUSAL_BY_STATUS: Readonly<Record<number, string>> = { 403: 'forbidden', 404: 'notFound', 409: 'conflict' }

export type PaymentRefundField = 'amount' | 'reference'

/** Why a refund did not answer with the order: `field` is the form field it belongs to, `key` the locale key of its text. */
export interface PaymentRefundFailure {
  outcome: 'refused' | 'uncertain'
  field: PaymentRefundField | null
  key: string
}

/**
 * Only a 4xx confirms that nothing was recorded. Anything else (no answer, a gateway error, an unreadable answer) leaves the
 * outcome unknown: the person checks the order before recording it again.
 */
export function paymentRefundFailure(error: unknown): PaymentRefundFailure {
  const { status = 0, field } = (error ?? {}) as { status?: number; field?: string }
  if (status < 400 || status >= 500) return { outcome: 'uncertain', field: null, key: `${REFUND_ERRORS}.uncertain` }
  if (status === 422 && (field === 'amount' || field === 'reference')) return { outcome: 'refused', field, key: `${REFUND_ERRORS}.${field}` }
  const key = errorKeyFor(error, SHARED_REFUSAL_KEYS) ?? `${REFUND_ERRORS}.${REFUSAL_BY_STATUS[status] ?? 'failed'}`
  return { outcome: 'refused', field: null, key }
}
