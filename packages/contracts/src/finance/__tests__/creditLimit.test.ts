import { describe, expect, it } from 'vitest'
import {
  FINANCE_CREDIT_LIMIT_MAX,
  FinanceInvoiceDetailSchema,
  FinanceInvoicePostSchema,
  FinancePartnerCreditLimitPatchSchema,
  FinancePartnerCreditLimitSchema,
} from '..'
import { NO_APPROVAL_DETAIL } from './approval-samples'

const PARTNER_LIMIT = {
  partner_id: 42,
  currency: 'SAR',
  credit_limit: 50_000,
  use_partner_credit_limit: true,
  account_default_credit_limit: 10_000,
  open_cheque_amount: 2_500,
  can_manage: true,
}

const INVOICE_DETAIL = {
  id: 11,
  name: 'INV/2026/0001',
  move_type: 'out_invoice',
  state: 'posted',
  payment_state: 'not_paid',
  partner: { id: 42, name: 'Acme' },
  journal: { id: 1, name: 'Sales' },
  date: '2026-12-16',
  invoice_date: '2026-12-16',
  invoice_date_due: '2026-12-31',
  payment_term: null,
  currency: 'SAR',
  amount_untaxed: 1000,
  amount_tax: 150,
  amount_total: 1150,
  amount_residual: 1150,
  zatca_environment: null,
  schedule: { auto_post: 'no', until: null, origin_id: null, author: null, held: null },
  approval: NO_APPROVAL_DETAIL,
  ref: '',
  fiscal_position: null,
  debit_origin: null,
  credit_origin: null,
  reminder_email_missing: false,
  delivery: { status: 'not_sent', at: null, to: null, with_document: null },
  zatca: null,
  lines: [],
  allowed_actions: [],
  blocked_actions: [],
}

describe('FinancePartnerCreditLimitSchema', () => {
  it('accepts configured credit limit fields and rejects balances, exposure or extra keys', () => {
    expect(FinancePartnerCreditLimitSchema.parse(PARTNER_LIMIT)).toEqual(PARTNER_LIMIT)
    expect(FinancePartnerCreditLimitSchema.parse({
      ...PARTNER_LIMIT,
      credit_limit: 0,
      use_partner_credit_limit: false,
      account_default_credit_limit: 0,
      can_manage: false,
    })).toBeTruthy()
    expect(FinancePartnerCreditLimitSchema.parse({ ...PARTNER_LIMIT, open_cheque_amount: null }).open_cheque_amount).toBeNull()
    expect(FinancePartnerCreditLimitSchema.parse({ ...PARTNER_LIMIT, open_cheque_amount: 0 }).open_cheque_amount).toBe(0)
    const { open_cheque_amount: _omitted, ...without } = PARTNER_LIMIT
    expect(() => FinancePartnerCreditLimitSchema.parse(without)).toThrow()
    for (const bad of [
      { open_cheque_amount: -1 },
      { open_cheque_amount: '250' },
      { open_cheque_amount: Number.POSITIVE_INFINITY },
      { credit: 1200 },
      { credit_to_invoice: 500 },
      { exposure: 1700 },
      { partner_credit_warning: 'exceeded' },
      { balance: 1200 },
      { extra: true },
      { partner_id: 0 },
      { currency: '' },
      { credit_limit: -1 },
      { credit_limit: FINANCE_CREDIT_LIMIT_MAX + 1 },
      { credit_limit: Number.POSITIVE_INFINITY },
      { credit_limit: '50000' },
      { account_default_credit_limit: -0.01 },
      { use_partner_credit_limit: 'true' },
    ]) {
      expect(() => FinancePartnerCreditLimitSchema.parse({ ...PARTNER_LIMIT, ...bad })).toThrow()
    }
  })
})

describe('FinancePartnerCreditLimitPatchSchema', () => {
  it('accepts discriminated reset and override bodies', () => {
    const reset = {
      expected_credit_limit: 50_000,
      expected_default_credit_limit: 10_000,
      use_partner_credit_limit: false as const,
    }
    expect(FinancePartnerCreditLimitPatchSchema.parse(reset)).toEqual(reset)

    const override = {
      expected_credit_limit: 10_000,
      expected_default_credit_limit: 10_000,
      use_partner_credit_limit: true as const,
      credit_limit: 25_000,
    }
    expect(FinancePartnerCreditLimitPatchSchema.parse(override)).toEqual(override)

    const exemptZero = {
      expected_credit_limit: 10_000,
      expected_default_credit_limit: 10_000,
      use_partner_credit_limit: true as const,
      credit_limit: 0,
    }
    expect(FinancePartnerCreditLimitPatchSchema.parse(exemptZero)).toEqual(exemptZero)
  })

  it('rejects invalid discriminated combinations, equality with fallback, malformed numbers and extra keys', () => {
    for (const bad of [
      // Reset must not send credit_limit
      { expected_credit_limit: 50_000, expected_default_credit_limit: 10_000, use_partner_credit_limit: false, credit_limit: 10_000 },
      // Override must send credit_limit
      { expected_credit_limit: 10_000, expected_default_credit_limit: 10_000, use_partner_credit_limit: true },
      // Override must differ from fallback
      { expected_credit_limit: 10_000, expected_default_credit_limit: 10_000, use_partner_credit_limit: true, credit_limit: 10_000 },
      // Missing expected fields
      { use_partner_credit_limit: false },
      { expected_credit_limit: 0, use_partner_credit_limit: false },
      { expected_default_credit_limit: 0, use_partner_credit_limit: false },
      // Bad numbers
      { expected_credit_limit: -1, expected_default_credit_limit: 0, use_partner_credit_limit: false },
      { expected_credit_limit: 0, expected_default_credit_limit: Number.NaN, use_partner_credit_limit: false },
      { expected_credit_limit: 0, expected_default_credit_limit: 0, use_partner_credit_limit: true, credit_limit: -5 },
      { expected_credit_limit: 0, expected_default_credit_limit: 0, use_partner_credit_limit: true, credit_limit: 1e12 },
      { expected_credit_limit: 0, expected_default_credit_limit: 0, use_partner_credit_limit: true, credit_limit: '100' },
      // Extra keys
      { expected_credit_limit: 0, expected_default_credit_limit: 0, use_partner_credit_limit: false, credit: 0 },
    ]) {
      expect(() => FinancePartnerCreditLimitPatchSchema.parse(bad)).toThrow()
    }
  })
})

describe('FinanceInvoicePostSchema', () => {
  it('requires action-only warnings on post success and never permits them on FinanceInvoiceDetailSchema', () => {
    expect(FinanceInvoicePostSchema.parse({ ...INVOICE_DETAIL, warnings: [] }).warnings).toEqual([])
    expect(FinanceInvoicePostSchema.parse({ ...INVOICE_DETAIL, warnings: ['credit_limit_exceeded'] }).warnings).toEqual([
      'credit_limit_exceeded',
    ])
    expect(() => FinanceInvoicePostSchema.parse(INVOICE_DETAIL)).toThrow()
    expect(() => FinanceInvoicePostSchema.parse({ ...INVOICE_DETAIL, warnings: ['other_warning'] })).toThrow()
    expect(() => FinanceInvoicePostSchema.parse({ ...INVOICE_DETAIL, warnings: ['credit_limit_exceeded', 'credit_limit_exceeded'] })).toThrow()
    expect(() => FinanceInvoicePostSchema.parse({ ...INVOICE_DETAIL, warnings: [], credit: 100 })).toThrow()
    expect(() => FinanceInvoiceDetailSchema.parse({ ...INVOICE_DETAIL, warnings: [] })).toThrow()
    expect(() => FinanceInvoiceDetailSchema.parse({ ...INVOICE_DETAIL, warnings: ['credit_limit_exceeded'] })).toThrow()
  })
})
