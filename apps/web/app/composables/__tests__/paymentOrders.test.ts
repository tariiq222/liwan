import { describe, expect, it } from 'vitest'
import { PaymentOrderStatusSchema, PaymentRefundCreateSchema, PaymentTransactionStateSchema, type Me } from '@liwan/contracts'
import { ApiError } from '../useApi'
import {
  canOfferPaymentRefund, canRecordPaymentRefund, paymentOrderBadge, paymentOrderFiltersFromQuery, paymentOrderListParams,
  paymentRefundAmount, paymentRefundFailure, paymentTransactionBadge,
} from '../paymentOrders'

describe('the list query', () => {
  const params = (query: Record<string, unknown>) => paymentOrderListParams(paymentOrderFiltersFromQuery(query))

  it('asks for the first page of twenty when the address names nothing', () => {
    expect(params({})).toEqual({ limit: 20, offset: 0 })
  })

  it('carries the three filters and the page', () => {
    expect(params({ refund_due: 'true', needs_attention: 'false', state: 'cancelled', page: '3' }))
      .toEqual({ refund_due: 'true', needs_attention: 'false', state: 'cancelled', limit: 20, offset: 40 })
  })

  it.each([
    ['a flag that is not true or false', { refund_due: '1', needs_attention: 'yes' }],
    ['a state the server does not know', { state: 'paid' }],
    ['a page below one', { page: '0' }],
    ['a page that is not a whole number', { page: '1.5' }],
    ['a page that is not a number', { page: 'x' }],
    ['a key the list does not have', { q: 'S0001', sort: 'date', limit: '500' }],
  ])('drops %s', (_name, query) => {
    expect(params(query)).toEqual({ limit: 20, offset: 0 })
  })

  it('keeps the valid filters beside a dropped one', () => {
    expect(params({ refund_due: 'true', state: 'nope', page: '-2' })).toEqual({ refund_due: 'true', limit: 20, offset: 0 })
  })
})

describe('badges', () => {
  it('has a tone and its own label for every order status', () => {
    for (const status of PaymentOrderStatusSchema.options) {
      expect(paymentOrderBadge(status)).toEqual({ tone: expect.any(String), labelKey: `payments.onlineOrders.status.${status}` })
    }
    expect(paymentOrderBadge('paid').tone).toBe('success')
  })

  it('has a tone and its own label for every transaction state, neutral until the money moved', () => {
    for (const state of PaymentTransactionStateSchema.options) {
      expect(paymentTransactionBadge(state)).toEqual({ tone: expect.any(String), labelKey: `payments.onlineOrders.transactionState.${state}` })
    }
    for (const state of ['draft', 'pending', 'authorized'] as const) expect(paymentTransactionBadge(state).tone).toBe('neutral')
    expect(paymentTransactionBadge('done').tone).toBe('success')
    expect(paymentTransactionBadge('error').tone).toBe('destructive')
  })
})

describe('who may record a refund', () => {
  const identity = (change: Record<string, unknown> = {}) => ({
    role: 'member',
    capabilities: ['payments.orders.read', 'payments.refund'],
    platform: { readable_features: ['payments.enabled'], writable_features: ['payments.enabled'] },
    ...change,
  }) as unknown as Me

  it('is a holder of payments.refund while payments are writable', () => {
    expect(canRecordPaymentRefund(identity())).toBe(true)
  })

  it.each([
    ['a reader of the orders', { capabilities: ['payments.orders.read'] }],
    ['a system administrator without the capability', { role: 'admin', capabilities: ['payments.orders.read'] }],
    ['the vendor support account', { role: 'vendor' }],
    ['a read-only tenant', { platform: { readable_features: ['payments.enabled'], writable_features: [] } }],
    ['a tenant without payments', { platform: { readable_features: [], writable_features: [] } }],
  ])('is never %s', (_name, change) => {
    expect(canRecordPaymentRefund(identity(change))).toBe(false)
  })

  it('is nobody while the identity is not loaded', () => {
    expect(canRecordPaymentRefund(null)).toBe(false)
    expect(canRecordPaymentRefund(undefined)).toBe(false)
  })

  it('is offered only on an order with money to give back', () => {
    expect(canOfferPaymentRefund(identity(), { amount_to_refund: 0.01 })).toBe(true)
    expect(canOfferPaymentRefund(identity(), { amount_to_refund: 0 })).toBe(false)
    expect(canOfferPaymentRefund(identity(), undefined)).toBe(false)
    expect(canOfferPaymentRefund(identity({ role: 'vendor' }), { amount_to_refund: 10 })).toBe(false)
  })
})

describe('the refund amount', () => {
  const order = (amount_to_refund: number, partial_refunds = true, currency = 'SAR') => ({ amount_to_refund, partial_refunds, currency })
  const INVALID = { ok: false, key: 'payments.onlineOrders.refund.errors.amountInvalid' }
  const PRECISION = { ok: false, key: 'payments.onlineOrders.refund.errors.amountPrecision' }
  const ABOVE_DUE = { ok: false, key: 'payments.onlineOrders.refund.errors.amountAboveDue' }

  it('is the server\'s own number when the rules ask for the whole amount, whatever was typed', () => {
    for (const due of [57.5, 0.1 + 0.2, 1380.005]) {
      expect(paymentRefundAmount(order(due, false), '')).toEqual({ ok: true, amount: due })
      expect(paymentRefundAmount(order(due, false), '1')).toEqual({ ok: true, amount: due })
    }
  })

  it('takes a part of the amount due, up to all of it', () => {
    expect(paymentRefundAmount(order(115), '57.50')).toEqual({ ok: true, amount: 57.5 })
    expect(paymentRefundAmount(order(115), '0.01')).toEqual({ ok: true, amount: 0.01 })
    expect(paymentRefundAmount(order(115), '115')).toEqual({ ok: true, amount: 115 })
  })

  it('sends the server\'s own number when the typed amount is all that is due', () => {
    expect(paymentRefundAmount(order(0.1 + 0.2), '0.30')).toEqual({ ok: true, amount: 0.1 + 0.2 })
  })

  it('reads Arabic digits and marks', () => {
    expect(paymentRefundAmount(order(2000), '١٬٢٣٤٫٥')).toEqual({ ok: true, amount: 1234.5 })
  })

  it.each(['', '  ', 'abc', '-5', '0', '0.00', '1e2'])('refuses %j as no amount above zero', (input) => {
    expect(paymentRefundAmount(order(115), input)).toEqual(INVALID)
  })

  it('refuses one minor unit above the amount due', () => {
    expect(paymentRefundAmount(order(115), '115.01')).toEqual(ABOVE_DUE)
    expect(paymentRefundAmount(order(1.1), '1.11')).toEqual(ABOVE_DUE)
    expect(paymentRefundAmount(order(115), '9999999999999')).toEqual(ABOVE_DUE)
    expect(paymentRefundAmount(order(0), '1')).toEqual(ABOVE_DUE)
  })

  it('takes the decimals of the order\'s currency', () => {
    expect(paymentRefundAmount(order(10.125, true, 'OMR'), '10.124')).toEqual({ ok: true, amount: 10.124 })
    expect(paymentRefundAmount(order(10.125, true, 'OMR'), '10.126')).toEqual(ABOVE_DUE)
    expect(paymentRefundAmount(order(10.125, true, 'OMR'), '1.0001')).toEqual(PRECISION)
    expect(paymentRefundAmount(order(115), '1.005')).toEqual(PRECISION)
    expect(paymentRefundAmount(order(500, true, 'JPY'), '1.5')).toEqual(PRECISION)
  })
})

describe('a refund that did not answer with the order', () => {
  const ERRORS = 'payments.onlineOrders.refund.errors'

  it('puts a 422 on its field', () => {
    for (const field of ['amount', 'reference'] as const) {
      expect(paymentRefundFailure(new ApiError(422, 'invalid', 'x', field))).toEqual({ outcome: 'refused', field, key: `${ERRORS}.${field}` })
    }
    expect(paymentRefundFailure(new ApiError(422, 'invalid', 'x', 'other'))).toEqual({ outcome: 'refused', field: null, key: `${ERRORS}.failed` })
  })

  it('words the conflict, the missing right and the missing order', () => {
    expect(paymentRefundFailure(new ApiError(409, 'conflict', 'x'))).toEqual({ outcome: 'refused', field: null, key: `${ERRORS}.conflict` })
    expect(paymentRefundFailure(new ApiError(403, 'forbidden', 'x'))).toEqual({ outcome: 'refused', field: null, key: `${ERRORS}.forbidden` })
    expect(paymentRefundFailure(new ApiError(404, 'not_found', 'x'))).toEqual({ outcome: 'refused', field: null, key: `${ERRORS}.notFound` })
    expect(paymentRefundFailure(new ApiError(429, 'rate_limited', 'x'))).toEqual({ outcome: 'refused', field: null, key: `${ERRORS}.failed` })
  })

  it.each([
    [403, 'feature_not_included'],
    [403, 'tenant_read_only'],
    [409, 'request_context_changed'],
  ])('keeps the shared words of %i %s', (status, code) => {
    expect(paymentRefundFailure(new ApiError(status, code, 'x'))).toEqual({ outcome: 'refused', field: null, key: `errors.codes.${code}` })
  })

  it('is uncertain whenever no refusal confirmed that nothing was recorded', () => {
    const unreadable = PaymentRefundCreateSchema.safeParse({}).error
    for (const error of [new ApiError(0, 'http_error', 'offline'), new ApiError(502, 'http_error', 'x'), new ApiError(504, 'http_error', 'x'), new DOMException('x', 'AbortError'), unreadable, null]) {
      expect(paymentRefundFailure(error)).toEqual({ outcome: 'uncertain', field: null, key: `${ERRORS}.uncertain` })
    }
  })
})
