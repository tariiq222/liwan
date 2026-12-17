import { describe, expect, it } from 'vitest'
import {
  FinanceEntryTemplateCreateSchema,
  FinanceEntryTemplatePatchSchema,
  FinanceTemplateEntryCreateSchema,
  type FinanceEntryTemplateDetail,
} from '@liwan/contracts'
import {
  buildGeneratePayload,
  buildTemplateCreate,
  buildTemplatePatch,
  emptyTemplateDraft,
  generateDraftFromTemplate,
  hasGenerateErrors,
  hasTemplateErrors,
  templateDraftFromRecord,
  templateErrorKey,
  validTemplateFormula,
  validateGenerateDraft,
  validateTemplateDraft,
} from '../templateModel'

const stored: FinanceEntryTemplateDetail = {
  id: 1,
  name: 'Monthly rent',
  journal: { id: 2, name: 'Miscellaneous' },
  ref: 'RENT',
  lines: [
    {
      id: 10,
      sequence: 1,
      name: 'Rent expense',
      account: { id: 101, name: '510100 Rent' },
      partner: null,
      analytic_distribution: [],
      direction: 'debit',
      kind: 'input',
      formula: null,
    },
    {
      id: 11,
      sequence: 2,
      name: 'Accrued rent',
      account: { id: 201, name: '210200 Accrued' },
      partner: null,
      analytic_distribution: [],
      direction: 'credit',
      kind: 'computed',
      formula: 'L1',
    },
  ],
}

describe('validTemplateFormula', () => {
  it('accepts arithmetic over numbers, parentheses, unary signs, and earlier line codes', () => {
    const sequences = new Set([1, 2, 3])
    expect(validTemplateFormula('50', 3, sequences)).toBe(true)
    expect(validTemplateFormula('L1', 3, sequences)).toBe(true)
    expect(validTemplateFormula('(L1 + L2) * 0.15 - 10 / 2', 3, sequences)).toBe(true)
    expect(validTemplateFormula('-L1 + 100.5', 3, sequences)).toBe(true)
  })

  it('rejects forward/self references, unknown identifiers, and malformed syntax', () => {
    const sequences = new Set([1, 2, 3])
    expect(validTemplateFormula('', 2, sequences)).toBe(false)
    expect(validTemplateFormula('L2', 2, sequences)).toBe(false)
    expect(validTemplateFormula('L1 + L3', 2, sequences)).toBe(false)
    expect(validTemplateFormula('L1 + foo', 2, sequences)).toBe(false)
    expect(validTemplateFormula('L1 +', 2, sequences)).toBe(false)
    expect(validTemplateFormula('(L1 + 1', 2, sequences)).toBe(false)
    expect(validTemplateFormula('L0', 2, new Set([0, 1, 2]))).toBe(false)
  })
})

describe('template form draft & payloads', () => {
  it('validates duplicate sequences and invalid computed formulas', () => {
    const draft = emptyTemplateDraft()
    draft.name = 'Rent'
    draft.journalId = 2
    draft.lines[0]!.accountId = 101
    draft.lines[0]!.name = 'Debit'
    draft.lines[0]!.sequence = '1'
    draft.lines[1]!.accountId = 201
    draft.lines[1]!.name = 'Credit'
    draft.lines[1]!.sequence = '1'
    expect(hasTemplateErrors(validateTemplateDraft(draft))).toBe(true)

    draft.lines[1]!.sequence = '2'
    draft.lines[1]!.kind = 'computed'
    draft.lines[1]!.formula = 'L2'
    expect(validateTemplateDraft(draft).lines[1]!.formula).toBe(true)

    draft.lines[1]!.formula = 'L1'
    expect(hasTemplateErrors(validateTemplateDraft(draft))).toBe(false)
    const createBody = buildTemplateCreate(draft)
    expect(FinanceEntryTemplateCreateSchema.parse(createBody)).toEqual(createBody)
  })

  it('builds a minimal patch when only header fields change', () => {
    const initial = templateDraftFromRecord(stored)
    const draft = structuredClone(initial)
    draft.ref = 'RENT-2027'
    const patch = buildTemplatePatch(draft, initial)
    expect(FinanceEntryTemplatePatchSchema.parse(patch)).toEqual({ ref: 'RENT-2027' })
  })
})

describe('template generate draft & payload', () => {
  it('builds a contract-valid payload with input amounts and optional schedule', () => {
    const draft = generateDraftFromTemplate(stored)
    expect(draft.amounts).toHaveLength(1)
    expect(draft.amounts[0]!.sequence).toBe(1)

    expect(hasGenerateErrors(validateGenerateDraft(draft))).toBe(true)

    draft.date = '2026-12-31'
    draft.amounts[0]!.amount = '12000'
    draft.enableSchedule = true
    draft.autoPost = 'monthly'
    draft.until = '2026-12-01'
    expect(validateGenerateDraft(draft).untilBeforeDate).toBe(true)

    draft.until = '2027-12-31'
    expect(hasGenerateErrors(validateGenerateDraft(draft))).toBe(false)
    const body = buildGeneratePayload(draft, stored.ref)
    expect(FinanceTemplateEntryCreateSchema.parse(body)).toEqual({
      date: '2026-12-31',
      ref: 'RENT',
      amounts: [{ sequence: 1, amount: 12000 }],
      schedule: { auto_post: 'monthly', until: '2027-12-31' },
    })
  })

  it('sends empty ref when clearing a non-empty template default ref and omits ref when both are empty', () => {
    const draft = generateDraftFromTemplate(stored)
    draft.date = '2026-12-31'
    draft.amounts[0]!.amount = '12000'
    draft.ref = '   '
    const cleared = buildGeneratePayload(draft, stored.ref)
    expect(FinanceTemplateEntryCreateSchema.parse(cleared)).toEqual({
      date: '2026-12-31',
      ref: '',
      amounts: [{ sequence: 1, amount: 12000 }],
    })

    const noDefault = buildGeneratePayload(draft, '')
    expect(FinanceTemplateEntryCreateSchema.parse(noDefault)).toEqual({
      date: '2026-12-31',
      amounts: [{ sequence: 1, amount: 12000 }],
    })
    expect('ref' in noDefault).toBe(false)
  })

  it('maps template-specific error codes', () => {
    expect(templateErrorKey('name_taken')).toBe('finance.recurring.errors.nameTaken')
    expect(templateErrorKey('template_formula_invalid')).toBe('finance.recurring.errors.formulaInvalid')
    expect(templateErrorKey('template_amounts_mismatch')).toBe('finance.recurring.errors.amountsMismatch')
    expect(templateErrorKey('unbalanced')).toBe('financeAccounting.errors.unbalanced')
    expect(templateErrorKey('module_disabled')).toBe('finance.recurring.errors.moduleDisabled')
  })
})
