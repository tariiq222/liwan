import {
  decodePayReturn,
  encodePayReturn,
  payReturnPath,
  PayableInvoiceSchema,
  PayableOrderSchema,
  PaymentLinkSchema,
  PaymentSettingsSchema,
  PaymentSettingsUpdateSchema,
  PaymentRedirectSchema,
  PaymentStartSchema,
} from '../index'

const INVOICE = {
  id: 11,
  merchant: 'My Company',
  company_contact: { phone: '+966114445555', email: 'billing@liwan.test' },
  company_vat: '300000000000003',
  company_registry: '1010999999',
  number: 'INV/2026/00001',
  due_date: '2026-11-27',
  currency: 'SAR',
  amount_untaxed: 100,
  amount_tax: 15,
  amount_total: 115,
  tax_applies: true,
  amount_due: 115,
  amount_paid: 0,
  status: 'payable',
  receipt: null,
  last_attempt_failed: false,
  options: [{ provider_id: 14, provider: 'Paymob', method_id: 3, method: 'card', method_name: 'Card' }],
}

describe('PayableInvoiceSchema', () => {
  it('is strict and carries no partner data', () => {
    expect(PayableInvoiceSchema.parse(INVOICE)).toEqual(INVOICE)
    expect(Object.keys(PayableInvoiceSchema.shape).sort()).toEqual(
      [
        'amount_due', 'amount_paid', 'amount_tax', 'amount_total', 'amount_untaxed', 'company_contact', 'company_registry',
        'company_vat', 'currency', 'due_date', 'id', 'last_attempt_failed', 'merchant', 'number', 'options',
        'receipt', 'status', 'tax_applies',
      ],
    )
    const paid = {
      ...INVOICE,
      status: 'paid',
      amount_total: 1000,
      amount_due: 0,
      amount_paid: 1000,
      options: [],
      receipt: { reference: 'INV/2026/00001-2', paid_at: '2026-11-27T10:00:00Z', method: 'card', method_name: 'بطاقة', amount: 600 },
    }
    expect(PayableInvoiceSchema.parse(paid)).toEqual(paid)
    expect(PayableInvoiceSchema.parse({ ...paid, receipt: { ...paid.receipt, method: null, method_name: null } }).receipt?.method).toBeNull()
    expect(PayableInvoiceSchema.parse({ ...INVOICE, last_attempt_failed: true }).last_attempt_failed).toBe(true)
    expect(() => PayableInvoiceSchema.parse({ ...INVOICE, amount_paid: -1 })).toThrow()
    expect(() => PayableInvoiceSchema.parse({ ...INVOICE, partner: 'Payer' })).toThrow()
    expect(() => PayableInvoiceSchema.parse({ ...INVOICE, status: 'refunded' })).toThrow()
    expect(() => PayableInvoiceSchema.parse({ ...paid, receipt: { ...paid.receipt, secret: 'x' } })).toThrow()
  })
})

describe('PayableOrderSchema', () => {
  it('names when an unpaid order expires instead of a due date', () => {
    const { due_date: _due, ...rest } = INVOICE
    const order = { ...rest, number: 'S00012', expires_at: '2026-10-28T11:00:00Z', invoice: null }
    expect(PayableOrderSchema.parse(order)).toEqual(order)
    expect(PayableOrderSchema.parse({ ...order, expires_at: null }).expires_at).toBeNull()
    expect(() => PayableOrderSchema.parse({ ...order, due_date: '2026-11-27' })).toThrow()
    expect(() => PayableOrderSchema.parse({ ...order, expires_at: '2026-10-28' })).toThrow()
  })

  it('says when a received payment is under review and whether the invoice of a paid order waits', () => {
    const { due_date: _due, ...rest } = INVOICE
    const order = { ...rest, expires_at: null, invoice: null }
    expect(PayableOrderSchema.parse({ ...order, status: 'under_review' }).status).toBe('under_review')
    for (const invoice of ['issued', 'preparing'] as const) expect(PayableOrderSchema.parse({ ...order, status: 'paid', invoice }).invoice).toBe(invoice)
    expect(() => PayableOrderSchema.parse({ ...order, status: 'paid', invoice: 'order_held' })).toThrow()
    expect(() => PayableInvoiceSchema.parse({ ...INVOICE, status: 'under_review' })).toThrow()
  })
})

describe('PaymentStartSchema', () => {
  it('accepts only the token and the chosen option, never an amount', () => {
    const body = { access_token: 'tok', provider_id: 14, payment_method_id: 3 }
    expect(PaymentStartSchema.parse(body)).toEqual(body)
    expect(() => PaymentStartSchema.parse({ ...body, amount: 1 })).toThrow()
    expect(() => PaymentStartSchema.parse({ ...body, access_token: '' })).toThrow()
  })
})

describe('PaymentRedirectSchema', () => {
  it('describes a get or post redirect with string fields', () => {
    const redirect = { redirect: { method: 'get', url: 'https://ksa.paymob.com/unifiedcheckout/', fields: { publicKey: 'pk' } } }
    expect(PaymentRedirectSchema.parse(redirect)).toEqual(redirect)
    expect(() => PaymentRedirectSchema.parse({ redirect: { ...redirect.redirect, method: 'put' } })).toThrow()
    expect(() => PaymentRedirectSchema.parse({ redirect: { ...redirect.redirect, url: '/relative' } })).toThrow()
  })
})

describe('PaymentLinkSchema', () => {
  it('is a pay-page path with its access token, never an absolute URL', () => {
    expect(PaymentLinkSchema.parse({ path: '/pay/invoice/11?access_token=ab-12' }).path).toBe('/pay/invoice/11?access_token=ab-12')
    expect(PaymentLinkSchema.parse({ path: '/pay/order/12?access_token=cd' }).path).toBe('/pay/order/12?access_token=cd')
    expect(() => PaymentLinkSchema.parse({ path: '/pay/refund/11?access_token=x' })).toThrow()
    expect(() => PaymentLinkSchema.parse({ path: 'https://evil.example/pay/invoice/11?access_token=x' })).toThrow()
    expect(() => PaymentLinkSchema.parse({ path: '/my/invoices/11?access_token=x' })).toThrow()
  })
})

describe('PaymentSettingsSchema', () => {
  it('bounds the expiry and accepts partial changes on a revision', () => {
    const settings = { unpaid_order_expiry_minutes: 60, invoice_when_paid: true, refund_policy: 'full', refund_amounts: 'due', system_admin_links: false, statement_portal: true, statement_cards: false, revision: 0 }
    expect(PaymentSettingsSchema.parse(settings)).toEqual(settings)
    expect(() => PaymentSettingsSchema.parse({ ...settings, unpaid_order_expiry_minutes: 4 })).toThrow()
    expect(() => PaymentSettingsSchema.parse({ ...settings, refund_policy: 'notice' })).toThrow()
    expect(PaymentSettingsUpdateSchema.parse({ revision: 1, refund_amounts: 'any' })).toEqual({ revision: 1, refund_amounts: 'any' })
    expect(PaymentSettingsUpdateSchema.parse({ revision: 1, invoice_when_paid: false })).toEqual({ revision: 1, invoice_when_paid: false })
    expect(PaymentSettingsUpdateSchema.parse({ revision: 1, statement_cards: true })).toEqual({ revision: 1, statement_cards: true })
    const { statement_portal: _portal, ...withoutPortal } = settings
    expect(() => PaymentSettingsSchema.parse(withoutPortal)).toThrow()
    // The tax mode is one establishment-wide stock setting now, not a payments field.
    expect(() => PaymentSettingsSchema.parse({ ...settings, tax_mode: 'included' })).toThrow()
    expect(() => PaymentSettingsUpdateSchema.parse({ revision: 1, tax_mode: 'added' })).toThrow()
    expect(() => PaymentSettingsUpdateSchema.parse({ invoice_when_paid: false })).toThrow()
    expect(() => PaymentSettingsUpdateSchema.parse({ revision: 1, unpaid_order_expiry_minutes: 1441 })).toThrow()
  })
})

describe('pay return cookie', () => {
  it('round-trips a document and token and refuses anything else', () => {
    for (const back of [{ kind: 'invoice', id: 11, accessToken: 'ab-12_C' }, { kind: 'order', id: 12, accessToken: 'tok' }] as const) {
      expect(decodePayReturn(encodePayReturn(back))).toEqual(back)
    }
    for (const value of [undefined, '', '11.tok', 'invoice.11', 'invoice.11.', 'refund.11.tok', 'invoice.x.tok', 'order.11.tok;evil', 'order.11.tok/../', `order.11.${'a'.repeat(129)}`]) {
      expect(decodePayReturn(value)).toBeNull()
    }
  })

  it('round-trips an invoice of a statement and refuses a malformed one', () => {
    const back = { kind: 'statement', id: 7, accessToken: 'ab-12_C', invoiceId: 11 } as const
    expect(encodePayReturn(back)).toBe('statement.7.ab-12_C.11')
    expect(decodePayReturn('statement.7.ab-12_C.11')).toEqual(back)
    for (const value of ['statement.7.tok', 'statement.7.tok.', 'statement.7.tok.x', 'statement.7..11', 'statement.x.tok.11', 'statement.7.tok.11.12', 'invoice.7.tok.11', `statement.7.${'a'.repeat(129)}.11`]) {
      expect(decodePayReturn(value)).toBeNull()
    }
  })

  it('names the page to return to', () => {
    expect(payReturnPath({ kind: 'invoice', id: 11, accessToken: 'ab-12' })).toBe('/pay/invoice/11/status?access_token=ab-12')
    expect(payReturnPath({ kind: 'order', id: 12, accessToken: 'cd' })).toBe('/pay/order/12/status?access_token=cd')
    expect(payReturnPath({ kind: 'statement', id: 7, accessToken: 'ef', invoiceId: 11 }))
      .toBe('/pay/statement/7/invoices/11?access_token=ef&returned=1')
  })
})
