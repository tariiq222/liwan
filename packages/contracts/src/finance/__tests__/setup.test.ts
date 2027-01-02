import {
  FinanceHardLockInputSchema,
  FinanceSetupFiscalInputSchema,
  FinanceSetupSchema,
  FinanceVatSummarySchema,
  FinanceWithholdingSummarySchema,
  FinanceZatcaReadinessSchema,
} from '..'

const ZATCA = {
  api_mode: 'sandbox',
  private_key_present: true,
  journals: [{ journal: { id: 7, name: 'Sales' }, onboarded: false, state: 'compliance_checked', expires_at: null, expiry_warning_days: null, renewable: false }],
  onboarded: false,
}
const SETUP = {
  chart: { loaded: true, template: 'sa', accounts_count: 178 },
  company: {
    name: 'شركة النور',
    vat: '300000000000003',
    vat_registered: true,
    company_registry: '1010000000',
    street: 'طريق الملك فهد',
    city: 'الرياض',
    state: { id: 1, name: 'Riyadh' },
    country: { id: 192, name: 'Saudi Arabia' },
    currency: 'SAR',
    missing_fields: [],
  },
  fiscal: {
    fiscalyear_last_day: 31,
    fiscalyear_last_month: 12,
    fiscalyear_lock_date: null,
    tax_lock_date: '2026-06-30',
    sale_lock_date: null,
    purchase_lock_date: null,
    hard_lock_date: null,
    transfer_account: { id: 7, name: '100001 Liquidity Transfer' },
    currency_exchange_journal: { id: 3, name: 'Exchange' },
    income_currency_exchange_account: null,
    expense_currency_exchange_account: null,
  },
  journals: { sale: 1, purchase: 1, bank: 1, cash: 1 },
  taxes: { sale_count: 8, purchase_count: 8, vat_15_present: true },
  zatca: ZATCA,
  ready: false,
  blockers: ['zatca_not_onboarded'],
  warnings: [],
}
const ROW = { tax: { id: 2, name: 'VAT 15%' }, rate: 15, base: 1000, tax_amount: 150 }
const SECTION = { taxes: [ROW], base: 1000, tax_amount: 150 }
const SUMMARY = {
  date_from: '2026-10-01',
  date_to: '2026-10-31',
  currency: 'SAR',
  sales: SECTION,
  purchases: { taxes: [{ ...ROW, base: 400, tax_amount: 60 }], base: 400, tax_amount: 60 },
  net_payable: 90,
}

describe('finance setup contracts', () => {
  it('accepts the setup status', () => {
    expect(FinanceSetupSchema.parse(SETUP)).toEqual(SETUP)
    const testLink = { ...ZATCA, journals: [{ ...ZATCA.journals[0], state: 'test_link' }] }
    const test = { ...SETUP, zatca: testLink, blockers: ['zatca_test_environment'], warnings: ['zatca_test_documents_allowed'] }
    expect(FinanceSetupSchema.parse(test)).toEqual(test)
    expect(() => FinanceSetupSchema.parse({ ...SETUP, warnings: ['made_up'] })).toThrow()
  })

  it('refuses an unknown blocker, a stray key and a secret smuggled into ZATCA', () => {
    expect(() => FinanceSetupSchema.parse({ ...SETUP, blockers: ['made_up'] })).toThrow()
    expect(() => FinanceSetupSchema.parse({ ...SETUP, extra: 1 })).toThrow()
    expect(() => FinanceZatcaReadinessSchema.parse({ ...ZATCA, private_key: 'x' })).toThrow()
    expect(() => FinanceZatcaReadinessSchema.parse({ ...ZATCA, installed: true })).toThrow()
  })

  it('validates the PATCH body', () => {
    expect(FinanceSetupFiscalInputSchema.parse({ fiscalyear_last_month: 6, tax_lock_date: null })).toBeTruthy()
    expect(() => FinanceSetupFiscalInputSchema.parse({ fiscalyear_last_month: 13 })).toThrow()
    expect(() => FinanceSetupFiscalInputSchema.parse({ hard_lock_date: '2026-01-01' })).toThrow()
  })
})

describe('finance hard lock contract', () => {
  it('needs a date and the explicit confirmation, and nothing else', () => {
    expect(FinanceHardLockInputSchema.parse({ hard_lock_date: '2025-12-31', confirm: true })).toBeTruthy()
    expect(() => FinanceHardLockInputSchema.parse({ hard_lock_date: '2025-12-31' })).toThrow()
    expect(() => FinanceHardLockInputSchema.parse({ hard_lock_date: '2025-12-31', confirm: false })).toThrow()
    expect(() => FinanceHardLockInputSchema.parse({ hard_lock_date: null, confirm: true })).toThrow()
    expect(() => FinanceHardLockInputSchema.parse({ hard_lock_date: '2025-12-31', confirm: true, tax_lock_date: null })).toThrow()
  })
})

describe('finance VAT report contract', () => {
  it('accepts the summary and a fixed-amount tax with no rate', () => {
    expect(FinanceVatSummarySchema.parse(SUMMARY)).toEqual(SUMMARY)
    const fixed = { ...SUMMARY, sales: { ...SECTION, taxes: [{ ...ROW, rate: null }] } }
    expect(FinanceVatSummarySchema.parse(fixed)).toEqual(fixed)
  })

  it('refuses a malformed day and a stray key', () => {
    expect(() => FinanceVatSummarySchema.parse({ ...SUMMARY, date_from: '01/10/2026' })).toThrow()
    expect(() => FinanceVatSummarySchema.parse({ ...SUMMARY, total: 1 })).toThrow()
  })
})

describe('finance withholding report contract', () => {
  const WITHHOLDING = {
    date_from: '2026-10-01',
    date_to: '2026-10-31',
    currency: 'SAR',
    taxes: [{ tax: { id: 4, name: '5% WH R D' }, rate: 5, base: 1000, withheld: 50 }],
    base: 1000,
    withheld: 50,
  }

  it('accepts the summary and a fixed-amount tax with no rate', () => {
    expect(FinanceWithholdingSummarySchema.parse(WITHHOLDING)).toEqual(WITHHOLDING)
    const fixed = { ...WITHHOLDING, taxes: [{ ...WITHHOLDING.taxes[0], rate: null }] }
    expect(FinanceWithholdingSummarySchema.parse(fixed)).toEqual(fixed)
  })

  it('refuses a malformed day and a stray key', () => {
    expect(() => FinanceWithholdingSummarySchema.parse({ ...WITHHOLDING, date_to: '31/10/2026' })).toThrow()
    expect(() => FinanceWithholdingSummarySchema.parse({ ...WITHHOLDING, net: 1 })).toThrow()
    expect(() => FinanceWithholdingSummarySchema.parse({ ...WITHHOLDING, taxes: [{ ...WITHHOLDING.taxes[0], x: 1 }] })).toThrow()
  })
})
