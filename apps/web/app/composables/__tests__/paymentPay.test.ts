import { describe, expect, it } from 'vitest'
import { decodePayReturn, type PayableInvoice, type PayableOrder, type PaymentOption } from '@liwan/contracts'
import {
  PAY_POLL_INTERVAL_MS,
  formatPayAmount,
  formatPayDate,
  formatPayDateTime,
  gatewayUrl,
  isInvalidLink,
  optionKey,
  payDeadline,
  payKindOf,
  payLinkOf,
  paymentMethodPresentation,
  paymentOrderRemainingMinutes,
  payReturnCookie,
  payStatusView,
  pollDelay,
  redirectUrl,
  startBody,
  startErrorKey,
  statementAddressOf,
  statementInvoiceLinkOf,
  statementPagePath,
} from '../paymentPay'

const OPTION: PaymentOption = { provider_id: 7, provider: 'paymob', method_id: 12, method: 'mada', method_name: 'مدى' }
const LINK = { kind: 'invoice', id: 42, token: 'abc_DEF-123' } as const

describe('payKindOf', () => {
  it('names the two kinds of document a pay address may hold', () => {
    expect(payKindOf('invoice')).toBe('invoice')
    expect(payKindOf('order')).toBe('order')
  })

  it.each([['another word', 'refund'], ['another case', 'Invoice'], ['a plural', 'orders'], ['nothing', undefined], ['two values', ['invoice', 'order']]])('refuses %s', (_name, kind) => {
    expect(payKindOf(kind)).toBeNull()
  })
})

describe('payLinkOf', () => {
  it('reads the kind, id and token of a pay address', () => {
    expect(payLinkOf('invoice', '42', 'abc_DEF-123')).toEqual(LINK)
    expect(payLinkOf('order', '42', 'abc_DEF-123')).toEqual({ ...LINK, kind: 'order' })
  })

  it.each([
    ['a kind of another word', 'refund', '42', 'tok'],
    ['a missing kind', undefined, '42', 'tok'],
    ['a missing token', 'invoice', '42', undefined],
    ['a token given twice', 'invoice', '42', ['a', 'b']],
    ['an empty token', 'invoice', '42', ''],
    ['a token with other characters', 'order', '42', 'a b'],
    ['a token that is too long', 'invoice', '42', 'a'.repeat(129)],
    ['an id that is not a number', 'invoice', 'abc', 'tok'],
    ['an id of zero', 'order', '0', 'tok'],
    ['an id with a sign', 'invoice', '-4', 'tok'],
    ['an id with a leading zero', 'invoice', '04', 'tok'],
    ['an id given twice', 'order', ['1', '2'], 'tok'],
  ])('refuses %s', (_name, kind, id, token) => {
    expect(payLinkOf(kind, id, token)).toBeNull()
  })
})

describe('isInvalidLink', () => {
  it('is the 404 the server answers for any wrong id, wrong token or expired link', () => {
    expect(isInvalidLink({ status: 404, code: 'not_found' })).toBe(true)
  })

  it('is not any other failure', () => {
    expect(isInvalidLink({ status: 500, code: 'http_error' })).toBe(false)
    expect(isInvalidLink(new Error('network'))).toBe(false)
    expect(isInvalidLink(null)).toBe(false)
    expect(isInvalidLink(undefined)).toBe(false)
  })
})

describe('the start request', () => {
  it('identifies an option by provider and method together', () => {
    expect(optionKey(OPTION)).toBe('7:12')
    expect(optionKey({ ...OPTION, method_id: 11 })).not.toBe(optionKey(OPTION))
  })

  it('sends only the token and the chosen option; amount, currency and payer come from the document', () => {
    expect(startBody(LINK, OPTION)).toEqual({ access_token: 'abc_DEF-123', provider_id: 7, payment_method_id: 12 })
  })

  it('words the refusals the pay page knows, under the document\'s kind where the text names it, and leaves the rest generic', () => {
    expect(startErrorKey('invoice', { code: 'not_payable' })).toBe('payments.pay.invoice.errors.notPayable')
    expect(startErrorKey('order', { code: 'not_payable' })).toBe('payments.pay.order.errors.notPayable')
    expect(startErrorKey('order', { code: 'payment_in_progress' })).toBe('payments.pay.order.errors.inProgress')
    expect(startErrorKey('invoice', { code: 'payment_unavailable' })).toBe('payments.pay.errors.unavailable')
    expect(startErrorKey('order', { code: 'invalid' })).toBeNull()
    expect(startErrorKey('invoice', new Error('offline'))).toBeNull()
  })
})

describe('payReturnCookie', () => {
  it('stores the kind, id and token the return route decodes, on its path, for an hour', () => {
    const cookie = payReturnCookie(LINK, false)
    expect(cookie).toBe('liwan_pay_return=invoice.42.abc_DEF-123; Path=/payment; Max-Age=3600; SameSite=Lax')
    const value = cookie.split(';')[0]!.split('=')[1]
    expect(decodePayReturn(value)).toEqual({ kind: 'invoice', id: 42, accessToken: 'abc_DEF-123' })
  })

  it('carries an order back to the order\'s status page', () => {
    const value = payReturnCookie({ ...LINK, kind: 'order' }, false).split(';')[0]!.split('=')[1]
    expect(decodePayReturn(value)).toEqual({ kind: 'order', id: 42, accessToken: 'abc_DEF-123' })
  })

  it('is Secure on https only', () => {
    expect(payReturnCookie(LINK, true)).toMatch(/; Secure$/)
    expect(payReturnCookie(LINK, false)).not.toContain('Secure')
  })
})

describe('the gateway redirect', () => {
  const redirect = (url: string, fields: Record<string, string> = {}) => ({ method: 'get' as const, url, fields })

  it('opens a get redirect at its address with the fields as query', () => {
    expect(redirectUrl(redirect('https://pay.example/checkout', { payment_token: 'pt 1', ref: 'a&b' })))
      .toBe('https://pay.example/checkout?payment_token=pt+1&ref=a%26b')
  })

  it('keeps the query the address already has, and lets a field replace a parameter of the same name', () => {
    expect(redirectUrl(redirect('https://pay.example/checkout?lang=ar&token=old', { token: 'new' })))
      .toBe('https://pay.example/checkout?lang=ar&token=new')
  })

  it('opens an address with no fields as it is', () => {
    expect(redirectUrl(redirect('https://pay.example/checkout'))).toBe('https://pay.example/checkout')
  })

  it.each(['javascript:alert(1)', 'data:text/html,x', 'ftp://pay.example/x'])('never sends the browser to %s', (url) => {
    expect(() => gatewayUrl(redirect(url))).toThrow('web address')
    expect(() => redirectUrl(redirect(url))).toThrow('web address')
  })
})

describe('the status page window', () => {
  it('re-reads a document that is still waiting for its payment while the window is open', () => {
    expect(pollDelay('payable', true)).toBe(PAY_POLL_INTERVAL_MS)
    expect(pollDelay('processing', true)).toBe(PAY_POLL_INTERVAL_MS)
    expect(PAY_POLL_INTERVAL_MS).toBe(3000)
  })

  it('stops when the window closes, and never re-reads a settled or unreadable document', () => {
    expect(pollDelay('payable', false)).toBe(false)
    expect(pollDelay('processing', false)).toBe(false)
    expect(pollDelay('paid', true)).toBe(false)
    expect(pollDelay('under_review', true)).toBe(false)
    expect(pollDelay('not_payable', true)).toBe(false)
    expect(pollDelay('covered', true)).toBe(false)
    expect(pollDelay(undefined, true)).toBe(false)
  })

  it('tells the payer paid, covered, processing or not payable as they are', () => {
    expect(payStatusView('covered', true)).toBe('covered')
    expect(payStatusView('covered', false, true)).toBe('covered')
    expect(payStatusView('paid', true)).toBe('paid')
    expect(payStatusView('paid', false)).toBe('paid')
    expect(payStatusView('processing', true)).toBe('processing')
    expect(payStatusView('processing', false)).toBe('processing')
    expect(payStatusView('under_review', true)).toBe('underReview')
    expect(payStatusView('not_payable', true)).toBe('notPayable')
  })

  it('treats a payable document as still being confirmed until the window closes, then as not paid', () => {
    expect(payStatusView('payable', true)).toBe('confirming')
    expect(payStatusView('payable', false)).toBe('notPaid')
  })

  it('stops immediately when the last attempt already failed, and marks the view notPaid', () => {
    expect(pollDelay('payable', true, true)).toBe(false)
    expect(payStatusView('payable', true, true)).toBe('notPaid')
    // A later processing payment still polls even if an earlier attempt had failed.
    expect(pollDelay('processing', true, true)).toBe(PAY_POLL_INTERVAL_MS)
  })
})

describe('paymentMethodPresentation', () => {
  it('maps known payment method codes to localized names, hints and icons without exposing gateway names', () => {
    expect(paymentMethodPresentation('mada')).toEqual({ labelKey: 'payments.pay.methodNames.mada', hintKey: 'payments.pay.methodHints.mada', icon: 'i-lucide-credit-card' })
    expect(paymentMethodPresentation('apple_pay')).toEqual({ labelKey: 'payments.pay.methodNames.apple_pay', hintKey: 'payments.pay.methodHints.apple_pay', icon: 'i-lucide-smartphone' })
    expect(paymentMethodPresentation('custom_wallet')).toEqual({ labelKey: null, hintKey: null, icon: 'i-lucide-credit-card' })
  })
})

describe('paymentOrderRemainingMinutes', () => {
  it('returns remaining minutes within the 1-hour cap, 0 under a minute, and null when past or beyond 1 hour', () => {
    const now = Date.parse('2026-10-31T10:00:00Z')
    expect(paymentOrderRemainingMinutes('2026-10-31T10:00:45Z', now)).toBe(0)
    expect(paymentOrderRemainingMinutes('2026-10-31T10:45:00Z', now)).toBe(45)
    expect(paymentOrderRemainingMinutes('2026-10-31T11:00:00Z', now)).toBe(60)
    expect(paymentOrderRemainingMinutes('2026-10-31T12:00:00Z', now)).toBeNull()
    expect(paymentOrderRemainingMinutes('2026-10-31T09:55:00Z', now)).toBeNull()
    expect(paymentOrderRemainingMinutes(null, now)).toBeNull()
  })
})

describe('formatPayAmount', () => {
  it('writes Latin digits with grouping and the currency\'s own decimals, without the currency code', () => {
    expect(formatPayAmount(1380, 'SAR')).toBe('1,380.00')
    expect(formatPayAmount(16905.5, 'SAR')).toBe('16,905.50')
    expect(formatPayAmount(12.345, 'OMR')).toBe('12.345')
    expect(formatPayAmount(5000, 'JPY')).toBe('5,000')
  })
})

describe('formatPayDate', () => {
  it('writes a long Gregorian date with Latin digits in the UI language, whatever the browser time zone', () => {
    expect(formatPayDate('2026-10-31', 'en')).toBe('October 31, 2026')
    expect(formatPayDate('2026-10-31', 'ar')).toMatch(/^31 .+ 2026$/)
    expect(formatPayDate('2026-10-31T23:30:00', 'en')).toBe('October 31, 2026')
  })

  it('shows the server text unchanged when it is not a date', () => {
    expect(formatPayDate('soon', 'en')).toBe('soon')
    expect(formatPayDate('2026-13-45', 'en')).toBe('2026-13-45')
  })
})

describe('formatPayDateTime', () => {
  // The time is shown in the reader's own zone, which differs between machines: assert the shape, not the hour.
  it('writes a long Gregorian date and the time with Latin digits in the UI language', () => {
    expect(formatPayDateTime('2026-10-31T12:30:00Z', 'en')).toMatch(/^(October 31|November 1), 2026 at \d{1,2}:30\s(AM|PM)$/)
    expect(formatPayDateTime('2026-10-31T12:30:00Z', 'ar')).toMatch(/^(31 أكتوبر|1 نوفمبر) 2026.*\d{1,2}:30/)
    expect(formatPayDateTime('2026-10-31T12:30:00Z', 'ar')).not.toMatch(/[\u0660-\u0669]/)
  })

  it('shows the server text unchanged when it is not a moment', () => {
    expect(formatPayDateTime('soon', 'en')).toBe('soon')
  })
})

describe('payDeadline', () => {
  const shared = {
    id: 2, merchant: 'M', company_contact: { phone: null, email: null }, company_vat: null, company_registry: null,
    number: 'N/1', currency: 'SAR', amount_untaxed: 8.7, amount_tax: 1.3, amount_total: 10, tax_applies: true, amount_due: 10, amount_paid: 0,
    status: 'payable' as const, options: [], receipt: null, last_attempt_failed: false,
  }
  const invoice: PayableInvoice = { ...shared, due_date: '2026-10-31' }
  const order: PayableOrder = { ...shared, expires_at: '2026-10-31T12:30:00Z', invoice: null }

  it('is the due day of an invoice, as a date only', () => {
    expect(payDeadline(invoice, 'en')).toBe('October 31, 2026')
  })

  it('is the expiry moment of an order, with the time', () => {
    expect(payDeadline(order, 'en')).toBe(formatPayDateTime('2026-10-31T12:30:00Z', 'en'))
    expect(payDeadline(order, 'en')).toMatch(/\d:30/)
  })

  it('is null for a document without one', () => {
    expect(payDeadline({ ...invoice, due_date: null }, 'en')).toBeNull()
    expect(payDeadline({ ...order, expires_at: null }, 'en')).toBeNull()
  })
})

describe('statement portal addresses', () => {
  it('reads a statement and one of its invoices', () => {
    expect(statementAddressOf('3', 'tok-3')).toEqual({ id: 3, token: 'tok-3' })
    expect(statementInvoiceLinkOf('3', '12', 'tok-3')).toEqual({ kind: 'statement', id: 3, invoiceId: 12, token: 'tok-3' })
  })

  it.each([['no token', '3', '12', undefined], ['a token of another shape', '3', '12', 'a b'], ['two tokens', '3', '12', ['a', 'b']], ['a bad id', 'x', '12', 'tok'], ['a bad invoice', '3', '0', 'tok']])('refuses %s', (_name, id, invoiceId, token) => {
    expect(statementInvoiceLinkOf(id, invoiceId, token)).toBeNull()
  })

  it('names the portal and the pages below it with the token', () => {
    expect(statementPagePath({ id: 3, token: 'tok-3' })).toBe('/pay/statement/3?access_token=tok-3')
    expect(statementPagePath({ id: 3, token: 'tok-3' }, 'invoices/12')).toBe('/pay/statement/3/invoices/12?access_token=tok-3')
  })

  it('remembers the statement and its invoice for the way back from the gateway', () => {
    const cookie = payReturnCookie({ kind: 'statement', id: 3, invoiceId: 12, token: 'tok-3' }, false)
    const value = cookie.slice(cookie.indexOf('=') + 1, cookie.indexOf(';'))
    expect(decodePayReturn(value)).toEqual({ kind: 'statement', id: 3, invoiceId: 12, accessToken: 'tok-3' })
  })
})
