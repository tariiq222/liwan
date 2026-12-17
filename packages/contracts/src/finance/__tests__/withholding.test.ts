import { describe, expect, it } from 'vitest'
import {
  FinanceActionBlockReasonSchema,
  FinanceInvoiceWithholdingPreviewSchema,
  FinanceLineTaxSchema,
  FinancePartnerPatchSchema,
  FinancePaymentRegisterSchema,
  FinancePaymentWithholdingLineSchema,
  FinancePaymentWithholdingPreviewSchema,
  FinanceSettingsPatchSchema,
  FinanceVendorWithholdingSchema,
} from '..'

const DEDUCTED = { tax: { id: 9, name: '5% WH R D' }, kind: 'D', base: 1000, amount: 50, currency: 'SAR', stage: 'posted' }
const GROSS = { tax: { id: 8, name: '5% WH R G' }, kind: 'G', base: 1000, amount: 52.63, currency: 'SAR', stage: 'estimated' }

describe('vendor withholding contracts', () => {
  it('reads the three modes and patches them alone', () => {
    expect(FinanceVendorWithholdingSchema.options).toEqual(['off', 'suggest', 'enforce'])
    expect(FinanceSettingsPatchSchema.parse({ revision: 3, vendor_withholding: 'enforce' })).toEqual({ revision: 3, vendor_withholding: 'enforce' })
    expect(() => FinanceSettingsPatchSchema.parse({ revision: 3, vendor_withholding: 'always' })).toThrow()
    expect(() => FinanceSettingsPatchSchema.parse({ revision: 3, vendor_withholding: null })).toThrow()
  })

  it('declares a partner non-resident with a boolean only', () => {
    expect(FinancePartnerPatchSchema.parse({ non_resident: true })).toEqual({ non_resident: true })
    expect(() => FinancePartnerPatchSchema.parse({ non_resident: 'yes' })).toThrow()
  })

  it('marks each tax of an invoice line with the withholding kind it is, null for any other tax', () => {
    for (const withholding of ['D', 'G', null]) {
      const tax = { id: 9, name: '5% WH R', withholding }
      expect(FinanceLineTaxSchema.parse(tax)).toEqual(tax)
    }
    expect(() => FinanceLineTaxSchema.parse({ id: 9, name: '5% WH R' })).toThrow()
    expect(() => FinanceLineTaxSchema.parse({ id: 9, name: '5% WH R', withholding: 'X' })).toThrow()
    expect(() => FinanceLineTaxSchema.parse({ id: 9, name: '5% WH R', withholding: null, rate: 5 })).toThrow()
  })

  it('keeps payment withholding rows strict', () => {
    expect(FinancePaymentWithholdingLineSchema.parse(DEDUCTED)).toEqual(DEDUCTED)
    expect(FinancePaymentWithholdingLineSchema.parse(GROSS)).toEqual(GROSS)
    expect(() => FinancePaymentWithholdingLineSchema.parse({ ...DEDUCTED, kind: 'X' })).toThrow()
    expect(() => FinancePaymentWithholdingLineSchema.parse({ ...DEDUCTED, stage: 'draft' })).toThrow()
    expect(() => FinancePaymentWithholdingLineSchema.parse({ ...DEDUCTED, account: 1 })).toThrow()
  })

  it('previews a registration with its blockers and never accepts typed withholding on the register body', () => {
    const preview = { amount: 1000, net_amount: 950, currency: 'SAR', withholding_lines: [DEDUCTED], blockers: [] }
    expect(FinancePaymentWithholdingPreviewSchema.parse(preview)).toEqual(preview)
    const details = { invoice_ids: [4], lines: { 4: [1] }, setup: [], full_amount: null, partner_ids: [] }
    const required = { code: 'withholding_required', details }
    expect(FinancePaymentWithholdingPreviewSchema.parse({ ...preview, blockers: [required] }).blockers).toEqual([required])
    const split = { code: 'withholding_split_required', details: { invoice_ids: [4, 5], lines: {}, setup: [], full_amount: 2000, partner_ids: [] } }
    expect(FinancePaymentWithholdingPreviewSchema.parse({ ...preview, blockers: [split] }).blockers).toEqual([split])
    const manual = { code: 'withholding_bill_first', details: { ...details, partner_ids: [7, 9] } }
    expect(FinancePaymentWithholdingPreviewSchema.parse({ ...preview, blockers: [manual] }).blockers).toEqual([manual])
    expect(() => FinancePaymentWithholdingPreviewSchema.parse({ ...preview, blockers: [{ ...manual, details: { ...details, partner_ids: ['x'] } }] })).toThrow()
    const setup = { code: 'withholding_setup_missing', details: { ...details, lines: {}, setup: ['tax_active', 'tax_cash_basis_journal_id'] } }
    expect(FinancePaymentWithholdingPreviewSchema.parse({ ...preview, blockers: [setup] }).blockers).toEqual([setup])
    expect(() => FinancePaymentWithholdingPreviewSchema.parse({ ...preview, blockers: ['withholding_required'] })).toThrow()
    expect(() => FinancePaymentWithholdingPreviewSchema.parse({ ...preview, blockers: [{ ...required, code: 'period_locked' }] })).toThrow()
    expect(() => FinancePaymentWithholdingPreviewSchema.parse({ ...preview, blockers: [{ ...setup, details: { ...setup.details, setup: ['journal'] } }] })).toThrow()
    expect(() => FinancePaymentWithholdingPreviewSchema.parse({ ...preview, blockers: [{ ...required, details: { invoice_ids: [4] } }] })).toThrow()
    const register = { invoice_ids: [1], amount: 1000, payment_date: '2026-10-10', journal_id: 3 }
    expect(() => FinancePaymentRegisterSchema.parse({ ...register, withholding_lines: [DEDUCTED] })).toThrow()
  })

  it('prompts on the invoice preview with the company options', () => {
    const prompt = {
      mode: 'enforce', applicable: true, missing_line_indexes: [1],
      options: [{ tax: { id: 9, name: '5% WH R D' }, kind: 'D', category: 'rental', rate: 5, active: false }],
    }
    expect(FinanceInvoiceWithholdingPreviewSchema.parse(prompt)).toEqual(prompt)
    expect(() => FinanceInvoiceWithholdingPreviewSchema.parse({ ...prompt, options: [{ ...prompt.options[0], category: 'rent' }] })).toThrow()
  })

  it('explains withholding refusals as blocked actions', () => {
    for (const reason of [
      'withholding_required', 'withholding_bill_first', 'withholding_registration_required', 'withholding_payment_reallocation',
      'withholding_setup_missing', 'withholding_split_required', 'withholding_mixed',
    ]) {
      expect(FinanceActionBlockReasonSchema.parse(reason)).toBe(reason)
    }
  })
})
