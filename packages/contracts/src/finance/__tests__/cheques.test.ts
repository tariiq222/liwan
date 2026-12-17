import { describe, expect, it } from 'vitest'
import {
  FinanceChequeBounceSchema,
  FinanceChequeCreateSchema,
  FinanceChequeDepositCreateSchema,
  FinanceChequeDepositPatchSchema,
  FinanceChequeMarkPrintedSchema,
  FinanceChequePatchSchema,
  FinanceChequeStatusSchema,
} from '..'

const base = { amount: 120, journal_id: 5, payment_date: '2026-12-01' }

describe('cheques', () => {
  it('accepts an invoice settlement or standalone payment, not both', () => {
    const invoice = { ...base, invoice_ids: [7], cheque_number: '000123' }
    const standalone = { ...base, payment_type: 'inbound', partner_id: 1, cheque_number: 'AB-12', cheque_bank_name: 'Bank' }
    expect(FinanceChequeCreateSchema.parse(invoice)).toEqual(invoice)
    expect(FinanceChequeCreateSchema.parse(standalone)).toEqual(standalone)
    for (const body of [base, { ...invoice, partner_id: 1 }, { ...standalone, invoice_ids: [7] }, { ...standalone, check_number: '123' }]) {
      expect(FinanceChequeCreateSchema.safeParse(body).success).toBe(false)
    }
  })

  it('enforces cheque input bounds and a maturity later than an explicitly given payment date', () => {
    expect(FinanceChequePatchSchema.parse({ maturity_date: null })).toEqual({ maturity_date: null })
    expect(FinanceChequePatchSchema.parse({ cheque_number: null, cheque_bank_name: null })).toEqual({ cheque_number: null, cheque_bank_name: null })
    for (const body of [{}, { cheque_number: '' }, { cheque_number: ' ' }, { cheque_bank_name: '' }, { cheque_bank_name: ' ' },
      { cheque_number: '1'.repeat(33) }, { cheque_bank_name: 'x'.repeat(121) },
      { payment_date: base.payment_date, maturity_date: base.payment_date }, { liwan_is_cheque: false }]) {
      expect(FinanceChequePatchSchema.safeParse(body).success).toBe(false)
    }
    const outbound = { ...base, payment_type: 'outbound', partner_id: 1 }
    for (const cheque_number of ['12A', '١٢', '1'.repeat(19)]) {
      expect(FinanceChequeCreateSchema.safeParse({ ...outbound, cheque_number }).success).toBe(false)
    }
    expect(FinanceChequeCreateSchema.safeParse({ ...outbound, cheque_number: null }).success).toBe(false)
    expect(FinanceChequeCreateSchema.safeParse({ ...outbound, cheque_bank_name: null }).success).toBe(false)
  })

  it('keeps the actions strict and the accounting status independent of printing', () => {
    expect(FinanceChequeMarkPrintedSchema.parse({ check_number: '000001' })).toEqual({ check_number: '000001' })
    expect(FinanceChequeMarkPrintedSchema.safeParse({ check_number: '١٢' }).success).toBe(false)
    expect(FinanceChequeBounceSchema.parse({ bounce_date: base.payment_date, reason: ' returned ' }).reason).toBe('returned')
    expect(FinanceChequeBounceSchema.safeParse({ bounce_date: base.payment_date, reason: ' ' }).success).toBe(false)
    expect(FinanceChequeStatusSchema.options).toEqual(['draft', 'in_hand', 'deposited', 'issued', 'cleared', 'bounced', 'canceled'])
  })

  it('supports a draft deposit and replacement of selected cheque IDs without editing the check journal', () => {
    const draft = { deposit_date: base.payment_date, journal_id: 5, bank_journal_id: 6 }
    expect(FinanceChequeDepositCreateSchema.parse(draft)).toEqual(draft)
    expect(FinanceChequeDepositCreateSchema.safeParse({ ...draft, cheque_ids: [7, 7] }).success).toBe(false)
    expect(FinanceChequeDepositPatchSchema.parse({ cheque_ids: [] })).toEqual({ cheque_ids: [] })
    expect(FinanceChequeDepositPatchSchema.safeParse({ journal_id: 9 }).success).toBe(false)
    expect(FinanceChequeDepositPatchSchema.safeParse({}).success).toBe(false)
  })
})
