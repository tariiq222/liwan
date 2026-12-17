import { describe, expect, it } from 'vitest'
import {
  FinanceEntryTemplateCreateSchema, FinanceEntryTemplatePatchSchema, FinanceRecurringHeldBellRowSchema,
  FinanceScheduleInputSchema, FinanceScheduleSchema, FinanceSettingsPatchSchema, FinanceTemplateEntryCreateSchema,
} from '..'

const input = { sequence: 1, account_id: 8, name: 'Rent', kind: 'input', direction: 'debit' }
const computed = { ...input, sequence: 2, kind: 'computed', direction: 'credit', formula: 'L1' }
const template = { name: 'Rent', journal_id: 7, lines: [input, computed] }
const schedule = { auto_post: 'monthly', until: '2027-12-31' }

describe('recurring documents', () => {
  it('keeps provenance read-only and allows an end date only on a periodic schedule', () => {
    const held = { auto_post: 'no', until: null, origin_id: 4, author: { id: 2, name: 'Sara' }, held: { reason: 'period_locked' } }
    expect(FinanceScheduleSchema.parse(held)).toEqual(held)
    expect(() => FinanceScheduleSchema.parse({ ...held, held: { reason: 'ignore' } })).toThrow()
    expect(FinanceScheduleInputSchema.parse(schedule)).toEqual(schedule)
    for (const bad of [held, { ...schedule, auto_post: 'at_date' }, { ...schedule, author: null }, { ...schedule, auto_post: 'no' }]) {
      expect(() => FinanceScheduleInputSchema.parse(bad)).toThrow()
    }
  })

  it('rejects duplicate sequences, misplaced formulas and non-template inputs', () => {
    expect(FinanceEntryTemplateCreateSchema.parse(template)).toEqual(template)
    expect(() => FinanceEntryTemplatePatchSchema.parse({})).toThrow()
    for (const line of [{ ...computed, sequence: 1 }, { ...computed, formula: undefined }, { ...computed, kind: 'input' }, { ...computed, tax_ids: [] }]) {
      expect(() => FinanceEntryTemplatePatchSchema.parse({ lines: [input, line] })).toThrow()
    }
    const amount = { sequence: 1, amount: 10 }
    const request = { date: '2026-12-31', amounts: [amount], schedule }
    expect(FinanceTemplateEntryCreateSchema.parse(request)).toEqual(request)
    expect(() => FinanceTemplateEntryCreateSchema.parse({ ...request, amounts: [amount, amount] })).toThrow()
  })

  it('distinguishes held notifications and restricts lock choices', () => {
    const row = { id: 5, kind: 'finance.recurring_held', move_id: 4, document: 'entry', title: 'Draft', body: 'Held', created_at: '', is_read: false }
    expect(FinanceRecurringHeldBellRowSchema.parse(row)).toEqual(row)
    expect(() => FinanceRecurringHeldBellRowSchema.parse({ ...row, document: 'payment' })).toThrow()
    expect(FinanceSettingsPatchSchema.parse({ revision: 1, recurring_on_lock: 'next_open_day' }).recurring_on_lock).toBe('next_open_day')
    expect(() => FinanceSettingsPatchSchema.parse({ revision: 1, recurring_on_lock: 'ignore' })).toThrow()
  })
})
