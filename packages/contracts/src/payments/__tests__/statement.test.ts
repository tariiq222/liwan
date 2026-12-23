import {
  StatementCardRemovedSchema,
  StatementCardRemoveSchema,
  StatementInvoiceListSchema,
  StatementInvoiceSchema,
  StatementLinkSchema,
  StatementPaymentListSchema,
  StatementPaymentSchema,
  StatementSchema,
} from '../index'

const STATEMENT = {
  id: 7,
  merchant: 'My Company',
  company_contact: { phone: '+966114445555', email: null },
  company_vat: '300000000000003',
  company_registry: null,
  customer_name: 'Customer',
  balances: [{ currency: 'SAR', amount_due: 115 }],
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
  amount_due: 115,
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
    const link = { customer_id: 3, issued_at: '2026-12-23T10:00:00Z', path: '/pay/statement/7?access_token=ab-12_C' }
    expect(StatementLinkSchema.parse(link)).toEqual(link)
    expect(StatementLinkSchema.parse({ customer_id: 3, issued_at: null, path: null }).path).toBeNull()
    for (const path of ['https://evil.example/pay/statement/7?access_token=x', '/pay/invoice/7?access_token=x', '/pay/statement/7?access_token=']) {
      expect(() => StatementLinkSchema.parse({ ...link, path })).toThrow()
    }
  })
})
