import { FinanceReconcileModelCreateSchema, FinanceReconcileModelPatchSchema, type FinanceReconcileModel } from '@liwan/contracts'
import { describe, expect, it } from 'vitest'
import { newRuleLine, rulePatch, ruleConditionParts, ruleCreate, ruleDraft, ruleProblem, type RuleDraft } from '../reconcileRuleForm'

const rule: FinanceReconcileModel = {
  id: 7,
  name: 'رسوم بنكية',
  active: true,
  sequence: 10,
  configured: true,
  match_journals: [{ id: 3, name: 'البنك الأهلي' }],
  match_partners: [],
  match_amount: 'lower',
  match_amount_min: 0,
  match_amount_max: -1,
  match_label: 'contains',
  match_label_param: 'رسوم',
  lines: [{
    id: 1, sequence: 10, account: { id: 40, name: '540001 رسوم بنكية' }, partner: null, label: 'رسوم', amount_type: 'percentage', amount_string: '100.0',
    taxes: [{ id: 5, name: 'ضريبة 15%' }], analytic_distribution: [{ account: { id: 9, name: 'الفرع الرئيسي', code: 'CC1' }, percent: 100 }],
  }],
}

const valid = (): RuleDraft => {
  const draft = ruleDraft()
  draft.name = 'عمولة'
  draft.labelMode = 'contains'
  draft.labelParam = 'عمولة'
  draft.lines[0]!.accountId = 40
  return draft
}

describe('the rule draft', () => {
  it('starts a new rule with one line for the whole remainder and no condition', () => {
    const draft = ruleDraft()
    expect(draft).toMatchObject({ name: '', amountMode: 'any', labelMode: 'any', journals: [], partners: [] })
    expect(draft.lines).toHaveLength(1)
    expect(draft.lines[0]).toMatchObject({ amountType: 'percentage', amountString: '100', accountId: null })
  })

  it('reads an existing rule into the form', () => {
    const draft = ruleDraft(rule)
    expect(draft).toMatchObject({ name: 'رسوم بنكية', sequence: 10, amountMode: 'lower', amountMax: '-1', labelMode: 'contains', labelParam: 'رسوم' })
    expect(draft.journals).toEqual([{ id: 3, name: 'البنك الأهلي' }])
    expect(draft.lines[0]).toMatchObject({ accountId: 40, taxes: [{ id: 5, name: 'ضريبة 15%' }], shares: [{ accountId: 9, percent: '100' }] })
  })
})

describe('what keeps a rule from being saved', () => {
  it('names the first problem', () => {
    expect(ruleProblem(ruleDraft())).toBe('name')
    const draft = ruleDraft()
    draft.name = 'x'
    expect(ruleProblem(draft)).toBe('condition')
    expect(ruleProblem(valid())).toBeNull()
  })

  it('needs the text of a label condition and a pattern that compiles', () => {
    const draft = valid()
    draft.labelParam = ' '
    expect(ruleProblem(draft)).toBe('labelParam')
    draft.labelMode = 'match_regex'
    draft.labelParam = '(unclosed'
    expect(ruleProblem(draft)).toBe('regex')
  })

  it('needs the limits its amount condition uses, in order', () => {
    const draft = valid()
    draft.amountMode = 'between'
    draft.amountMin = '5'
    expect(ruleProblem(draft)).toBe('amountRange')
    draft.amountMax = '1'
    expect(ruleProblem(draft)).toBe('amountRange')
    draft.amountMax = '9'
    expect(ruleProblem(draft)).toBeNull()
    draft.amountMode = 'lower'
    draft.amountMax = ' '
    expect(ruleProblem(draft)).toBe('amountRange')
  })

  it('checks every line: account, value by type and cost center shares', () => {
    const draft = valid()
    draft.lines[0]!.accountId = null
    expect(ruleProblem(draft)).toBe('account')
    draft.lines[0]!.accountId = 40
    for (const value of ['', '0', '101', 'abc']) {
      draft.lines[0]!.amountString = value
      expect(ruleProblem(draft)).toBe('amountValue')
    }
    draft.lines[0]!.amountType = 'fixed'
    draft.lines[0]!.amountString = '250'
    expect(ruleProblem(draft)).toBeNull()
    draft.lines[0]!.amountType = 'regex'
    draft.lines[0]!.amountString = '(\\d+)'
    expect(ruleProblem(draft)).toBeNull()
    draft.lines[0]!.amountString = '('
    expect(ruleProblem(draft)).toBe('regex')
    draft.lines[0]!.amountType = 'fixed'
    draft.lines[0]!.amountString = '5'
    draft.lines[0]!.shares = [{ accountId: 9, label: 'x', percent: '0' }]
    expect(ruleProblem(draft)).toBe('shares')
  })

  it('takes one to twenty lines', () => {
    const draft = valid()
    draft.lines = []
    expect(ruleProblem(draft)).toBe('lines')
    draft.lines = Array.from({ length: 21 }, () => ({ ...newRuleLine(), accountId: 40 }))
    expect(ruleProblem(draft)).toBe('lines')
  })
})

describe('the create body', () => {
  it('satisfies the contract and sends only the limits its amount mode uses', () => {
    const draft = valid()
    draft.amountMode = 'lower'
    draft.amountMax = '-1'
    draft.amountMin = '99'
    const body = ruleCreate(draft)
    expect(FinanceReconcileModelCreateSchema.safeParse(body).success).toBe(true)
    expect(body).toMatchObject({ match_amount: 'lower', match_amount_min: 0, match_amount_max: -1, match_label: 'contains', match_label_param: 'عمولة' })
    expect(body.lines[0]).toMatchObject({ account_id: 40, amount_type: 'percentage', amount_string: '100', tax_ids: [], analytic_distribution: {} })
  })

  it('clears the label text when there is no label condition', () => {
    const draft = valid()
    draft.labelMode = 'any'
    draft.partners = [{ id: 2, name: 'مصرف' }]
    expect(ruleCreate(draft)).toMatchObject({ match_label: null, match_label_param: '', match_partner_ids: [2] })
  })
})

describe('the patch body', () => {
  it('is empty when nothing changed', () => {
    expect(rulePatch(rule, ruleDraft(rule))).toBeNull()
  })

  it('sends the name alone for a rename', () => {
    const draft = ruleDraft(rule)
    draft.name = '  عمولة التحويل '
    expect(rulePatch(rule, draft)).toEqual({ name: 'عمولة التحويل' })
  })

  it('sends all the conditions when one changes, and all the lines when one changes', () => {
    const draft = ruleDraft(rule)
    draft.labelParam = 'عمولة'
    draft.lines[0]!.amountString = '50'
    const patch = rulePatch(rule, draft)!
    expect(FinanceReconcileModelPatchSchema.safeParse(patch).success).toBe(true)
    expect(Object.keys(patch).sort()).toEqual(['lines', 'match_amount', 'match_amount_max', 'match_amount_min', 'match_journal_ids', 'match_label', 'match_label_param', 'match_partner_ids'])
    expect(patch.lines?.[0]).toMatchObject({ amount_string: '50', tax_ids: [5], analytic_distribution: { 9: 100 } })
  })
})

describe('the conditions of a rule', () => {
  it('lists what it asks of a line, as message keys', () => {
    expect(ruleConditionParts(rule)).toEqual([
      { key: 'journals', params: { names: 'البنك الأهلي' } },
      { key: 'amount.lower', params: { min: '\u20660\u2069', max: '\u2066-1\u2069' } },
      { key: 'label.contains', params: { text: 'رسوم' } },
    ])
  })

  it('is empty for a rule that asks nothing', () => {
    expect(ruleConditionParts({ ...rule, match_journals: [], match_amount: null, match_label: null })).toEqual([])
  })
})
