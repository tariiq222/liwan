import { describe, expect, it } from 'vitest'
import { HrEosProvisionListSchema, HrEosProvisionResultSchema, HrPayrollRunSchema } from '..'

const RUN = {
  id: 4, month: '2026-10', state: 'approved', employee_count: 2,
  totals: { gross: 20000, deductions: 1800, gosi_employee: 1800, gosi_employer: 2400, net: 18200 },
  approved_at: '2026-10-31T10:00:00Z', currency: 'SAR', warnings: [], allowed_actions: ['post'], approved_by: { id: 2, name: 'Manager' },
  finance: { entry_id: null, entry_name: null, payment_id: null, payment_name: null },
}

describe('payroll posting results', () => {
  it('names staged drafts without setting the run to posted or paid and preserves the posted response', () => {
    const posted = { ...RUN, state: 'posted', finance: { ...RUN.finance, entry_id: 1, entry_name: 'MISC/1' } }
    const staged = { ...RUN, finance: { ...RUN.finance, draft_entry_id: 1, draft_payment_id: null } }
    const stagedPayment = { ...posted, finance: { ...posted.finance, draft_payment_id: 5 } }
    for (const run of [posted, staged, stagedPayment, { ...RUN, finance: null }]) expect(HrPayrollRunSchema.parse(run)).toEqual(run)
    for (const finance of [{ ...staged.finance, draft_entry_id: 0 }, { ...stagedPayment.finance, draft_payment_id: 1.5 }, { ...staged.finance, draft_entry_name: 'MISC/1' }]) {
      expect(() => HrPayrollRunSchema.parse({ ...RUN, finance })).toThrow()
    }
  })

  it('distinguishes a staged accrual from a posted accrual, while lists contain only posted provisions', () => {
    const posted = { month: '2026-12', entry_id: 7, entry_name: 'MISC/7', amount: 140.50 }
    const staged = { ...posted, state: 'draft', entry_name: null }
    expect(HrEosProvisionResultSchema.parse(posted)).toEqual(posted)
    expect(HrEosProvisionResultSchema.parse(staged)).toEqual(staged)
    expect(HrEosProvisionListSchema.parse({ items: [posted], total: 1 })).toEqual({ items: [posted], total: 1 })
    expect(() => HrEosProvisionListSchema.parse({ items: [staged], total: 1 })).toThrow()
    for (const value of [{ ...staged, state: 'pending' }, { ...staged, entry_id: 0 }, { ...staged, amount: Infinity }, { ...staged, extra: 1 }, { ...posted, entry_name: null }]) {
      expect(() => HrEosProvisionResultSchema.parse(value)).toThrow()
    }
  })
})
