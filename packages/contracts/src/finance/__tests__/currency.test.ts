import { describe, expect, it } from 'vitest'
import {
  CurrencyCodeSchema, CurrencyRateCreateSchema, CurrencyRateUpdateSchema, FinanceCurrencyRateListSchema,
  FinanceCurrencyPatchSchema, FinanceSettingsPatchSchema, FinanceSetupFiscalInputSchema,
  FxRevaluationPreviewSchema, FxRevaluationCreateSchema, FxRevaluationCancelSchema,
} from '..'

const date = '2026-01-31'
const basis_digest = 'a'.repeat(64)

describe('currency and FX', () => {
  it('requires a positive numeric rate, ISO date and a previous value on edit', () => {
    expect(CurrencyCodeSchema.parse('USD')).toBe('USD')
    expect(CurrencyCodeSchema.safeParse('usd').success).toBe(false)
    for (const rate of ['1', 0, -1, NaN, Infinity]) {
      expect(CurrencyRateCreateSchema.safeParse({ date, rate }).success).toBe(false)
    }
    expect(CurrencyRateCreateSchema.safeParse({ date: '2026-02-30', rate: 1 }).success).toBe(false)
    expect(CurrencyRateUpdateSchema.safeParse({ rate: 1 }).success).toBe(false)
    expect(CurrencyRateUpdateSchema.parse({ rate: 1, expected_rate: 2 })).toBeTruthy()
    expect(FinanceCurrencyPatchSchema.safeParse({ active: true }).success).toBe(false)
    expect(FinanceCurrencyRateListSchema.parse({ items: [{ id: 1, date, rate: 3.75, company_id: null }], total: 1 })).toBeTruthy()
  })
  it('supports both optional policies and nullable exchange references', () => {
    expect(FinanceSettingsPatchSchema.parse({ revision: 1, fx_revaluation_method: 'account_balances', fx_reversal: 'none' })).toBeTruthy()
    expect(FinanceSettingsPatchSchema.safeParse({ revision: 1, fx_reversal: 'yearly' }).success).toBe(false)
    expect(FinanceSetupFiscalInputSchema.parse({ currency_exchange_journal_id: 1, income_currency_exchange_account_id: null })).toBeTruthy()
  })
  it('pins the digest and reason and refuses user-supplied totals and unknown blockers', () => {
    const preview = {
      date, method: 'open_items', reversal: 'next_day', reversal_date: '2026-02-01', rates: [],
      totals: { gain: 0, loss: 0, net: 0 }, by_currency: [], lines: { items: [], total: 0 }, basis_digest,
      blockers: [{ code: 'missing_exchange_rate', details: { currencies: ['USD'] } }],
    }
    expect(FxRevaluationPreviewSchema.parse(preview)).toEqual(preview)
    expect(FxRevaluationPreviewSchema.safeParse({ ...preview, blockers: [{ code: 'unknown', details: {} }] }).success).toBe(false)
    expect(FxRevaluationCreateSchema.parse({ date, basis_digest })).toEqual({ date, basis_digest })
    expect(FxRevaluationCreateSchema.safeParse({ date, basis_digest: 'oops' }).success).toBe(false)
    expect(FxRevaluationCreateSchema.safeParse({ date, basis_digest, gain: 10 }).success).toBe(false)
    expect(FxRevaluationCancelSchema.safeParse({ revision: 1, reason: ' ' }).success).toBe(false)
  })
})
