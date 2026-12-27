import {
  PayableInvoiceSchema,
  StatementCardRemovedSchema,
  StatementCardRemoveSchema,
  StatementInvoiceListSchema,
  StatementInvoiceSchema,
  StatementLinkSchema,
  StatementPayableInvoiceSchema,
  StatementPaymentListSchema,
  StatementPaymentSchema,
  StatementSchema,
  StatementSettledSchema,
  StatementSettleSchema,
} from '../index'

const STATEMENT = {
  id: 7,
  merchant: 'My Company',
  company_contact: { phone: '+966114445555', email: null },
  company_vat: '300000000000003',
  company_registry: null,
  customer_name: 'Customer',
  balances: [{ currency: 'SAR', credit: 50, amount_due: 65 }],
  cards: [{ id: 5, brand: 'visa', last_four: '1111' }],
  card_provider_id: null,
}
const INVOICE = {
  id: 11,
  number: 'INV/2026/00001',
  date: '2026-11-01',
  due_date: null,
  currency: 'SAR',
  amount_total: 115,
  credit: 50,
  amount_due: 65,
  status: 'payable',
  overdue: false,
}
const PAYMENT = {
  reference: 'PBNK1/2026/00001',
  date: '2026-11-02',
  kind: 'payment',
  amount: 115,
  currency: 'SAR',
  online: true,
  invoice_numbers: ['INV/2026/00001'],
}

describe('StatementSchema', () => {
  it('is strict and carries no contact detail of the customer and no gateway token', () => {
    expect(StatementSchema.parse(STATEMENT)).toEqual(STATEMENT)
    expect(StatementSchema.parse({ ...STATEMENT, card_provider_id: 14 }).card_provider_id).toBe(14)
    for (const extra of [{ customer_id: 3 }, { customer_email: 'x@example.test' }, { access_token: 'tok' }]) {
      expect(() => StatementSchema.parse({ ...STATEMENT, ...extra })).toThrow()
    }
    expect(() => StatementSchema.parse({ ...STATEMENT, cards: [{ ...STATEMENT.cards[0], token_id: 'token_1' }] })).toThrow()
  })
})

describe('StatementInvoiceSchema', () => {
  it('is strict, dated and carries a payable status', () => {
    expect(StatementInvoiceListSchema.parse({ items: [INVOICE], total: 1 })).toEqual({ items: [INVOICE], total: 1 })
    expect(() => StatementInvoiceSchema.parse({ ...INVOICE, date: '2026-11-01T00:00:00Z' })).toThrow()
    expect(() => StatementInvoiceSchema.parse({ ...INVOICE, status: 'draft' })).toThrow()
    expect(() => StatementInvoiceSchema.parse({ ...INVOICE, access_token: 'tok' })).toThrow()
  })
})

describe('the credit of a statement', () => {
  const balance = STATEMENT.balances[0]
  const { credit: _credit, ...withoutCredit } = INVOICE

  it('is part of every balance and invoice, and never negative', () => {
    expect(StatementSchema.parse({ ...STATEMENT, balances: [{ ...balance, credit: 50, amount_due: 0 }] }).balances[0]!.credit).toBe(50)
    for (const wrong of [{ currency: 'SAR', amount_due: 115 }, { ...balance, credit: -1 }, { ...balance, amount_due: -1 }]) {
      expect(() => StatementSchema.parse({ ...STATEMENT, balances: [wrong] })).toThrow()
    }
    expect(() => StatementInvoiceSchema.parse(withoutCredit)).toThrow()
    expect(StatementInvoiceSchema.parse({ ...INVOICE, credit: 115, amount_due: 0, status: 'covered' }).status).toBe('covered')
  })

  it('extends the pay page of the invoice, whose own link knows neither the credit nor the covered status', () => {
    const page = {
      id: 11, merchant: 'My Company', company_contact: { phone: null, email: null }, company_vat: null, company_registry: null,
      number: 'INV/2026/00001', due_date: null, currency: 'SAR', amount_untaxed: 100, amount_tax: 15, amount_total: 115, tax_applies: true,
      amount_due: 115, amount_paid: 0, status: 'payable', receipt: null, last_attempt_failed: false, options: [],
    }
    const covered = { ...page, credit: 115, amount_due: 0, status: 'covered', settleable: true }
    expect(StatementPayableInvoiceSchema.parse(covered)).toEqual(covered)
    expect(() => StatementPayableInvoiceSchema.parse({ ...covered, settleable: undefined })).toThrow()
    expect(() => StatementPayableInvoiceSchema.parse(page)).toThrow()
    expect(() => StatementPayableInvoiceSchema.parse({ ...covered, customer_id: 3 })).toThrow()
    expect(PayableInvoiceSchema.parse(page)).toEqual(page)
    expect(() => PayableInvoiceSchema.parse({ ...page, credit: 115 })).toThrow()
    expect(() => PayableInvoiceSchema.parse({ ...page, status: 'covered' })).toThrow()
  })
})

describe('settling an invoice with the credit', () => {
  it('takes the access token only and answers where the invoice stands', () => {
    expect(StatementSettleSchema.parse({ access_token: 'tok' })).toEqual({ access_token: 'tok' })
    expect(() => StatementSettleSchema.parse({ access_token: 'tok', amount: 1 })).toThrow()
    expect(StatementSettledSchema.parse({ status: 'paid' })).toEqual({ status: 'paid' })
    expect(() => StatementSettledSchema.parse({ status: 'reversed' })).toThrow()
  })
})

describe('StatementPaymentSchema', () => {
  it('is strict and never negative', () => {
    expect(StatementPaymentListSchema.parse({ items: [PAYMENT], total: 1 })).toEqual({ items: [PAYMENT], total: 1 })
    expect(StatementPaymentSchema.parse({ ...PAYMENT, kind: 'refund', invoice_numbers: [] }).kind).toBe('refund')
    expect(() => StatementPaymentSchema.parse({ ...PAYMENT, amount: -1 })).toThrow()
    expect(() => StatementPaymentSchema.parse({ ...PAYMENT, provider_reference: 'x' })).toThrow()
  })
})

describe('statement card removal', () => {
  it('takes the access token only and answers that the card is removed', () => {
    expect(StatementCardRemoveSchema.parse({ access_token: 'tok' })).toEqual({ access_token: 'tok' })
    expect(() => StatementCardRemoveSchema.parse({ access_token: 'tok', card_id: 5 })).toThrow()
    expect(StatementCardRemovedSchema.parse({ removed: true })).toEqual({ removed: true })
    expect(() => StatementCardRemovedSchema.parse({ removed: false })).toThrow()
  })
})

describe('StatementLinkSchema', () => {
  it('is a portal path, never an absolute URL, or nothing while no link is issued', () => {
    const link = { customer_id: 3, issued_at: '2026-12-23T10:00:00Z', path: '/pay/statement/7?access_token=ab-12_C', can_issue: true }
    expect(StatementLinkSchema.parse(link)).toEqual(link)
    expect(StatementLinkSchema.parse({ ...link, issued_at: null, path: null }).path).toBeNull()
    expect(StatementLinkSchema.parse({ ...link, path: null, can_issue: false }).issued_at).toBe(link.issued_at)
    const { can_issue: _omitted, ...without } = link
    expect(() => StatementLinkSchema.parse(without)).toThrow()
    for (const path of ['https://evil.example/pay/statement/7?access_token=x', '/pay/invoice/7?access_token=x', '/pay/statement/7?access_token=']) {
      expect(() => StatementLinkSchema.parse({ ...link, path })).toThrow()
    }
  })
})
