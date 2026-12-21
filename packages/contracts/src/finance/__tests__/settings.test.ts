import { describe, expect, it } from 'vitest'
import {
  FINANCE_MODULE_KEYS,
  FINANCE_PAYMENT_REMINDER_MAX_COUNT,
  FINANCE_PAYMENT_REMINDER_OFFSET_MAX,
  FINANCE_PAYMENT_REMINDER_OFFSET_MIN,
  FinancePaymentReminderOffsetsSchema,
  FinanceSectionsSchema,
  FinanceSettingsPatchSchema,
  FinanceSettingsPresetListSchema,
  FinanceSettingsSchema,
} from '..'

const MODULES = {
  assets: true, budgets: true, analytic: true, multi_currency: true, recurring: false, cheques: false, approvals: false,
}
const POLICY = { approval: 'off', segregation: 'off', threshold: 0, process_id: null }
const POLICY_MAP = {
  customer_invoice: { ...POLICY, invoice_date_on_post: 'keep' }, vendor_bill: POLICY, payment: POLICY, entry: POLICY,
}
const SETTINGS = {
  modules: MODULES,
  statement_locked_lines: 'refuse_file',
  locked_depreciation: 'carry_forward',
  locked_bill_date: 'first_open_period',
  auto_match_scope: 'certain_only',
  recurring_on_lock: 'refuse_notify',
  cheques_postdated: 'off',
  scheduled_document_count: 0,
  fx_revaluation_method: 'open_items',
  fx_reversal: 'next_day',
  vendor_withholding: 'suggest',
  credit_limit_mode: 'off',
  credit_open_cheques: 'count',
  account_default_credit_limit: 0,
  payment_reminders_enabled: false,
  payment_reminder_offsets: [-3, 0, 7],
  branch_policy: 'inherit_parent',
  payment_posting_mode: 'immediate',
  approved_invoice_max_age_days: null,
  policy: POLICY_MAP,
  policy_source: { id: 1, name: 'Parent' },
  policy_inherited: false,
  policy_read_only: false,
  effective_source_revision: 1,
  own_policy: null,
  pending_approval_count: 0,
  can_manage: true,
  revision: 1,
}

describe('finance settings contract', () => {
  it('carries the seven module switches, the policy choices and nothing else', () => {
    expect(FINANCE_MODULE_KEYS).toEqual(Object.keys(MODULES))
    expect(FinanceSettingsSchema.parse(SETTINGS)).toEqual(SETTINGS)
    expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, modules: { ...MODULES, zatca: true } })).toThrow()
    expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, modules: { ...MODULES, assets: 'yes' } })).toThrow()
    expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, statement_locked_lines: 'import_all' })).toThrow()
    expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, locked_depreciation: 'skip' })).toThrow()
    expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, locked_bill_date: 'allow' })).toThrow()
    expect(FinanceSettingsSchema.parse({ ...SETTINGS, auto_match_scope: 'rules_with_review' }).auto_match_scope).toBe('rules_with_review')
    expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, auto_match_scope: 'always' })).toThrow()
    const { auto_match_scope: _scope, ...withoutScope } = SETTINGS
    expect(() => FinanceSettingsSchema.parse(withoutScope)).toThrow()
    expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, revision: 0 })).toThrow()
    expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, secret: 1 })).toThrow()
  })

  it('carries the switches alone for a reader without the settings right', () => {
    expect(FinanceSectionsSchema.parse({ modules: MODULES })).toEqual({ modules: MODULES })
    expect(() => FinanceSectionsSchema.parse(SETTINGS)).toThrow()
    expect(() => FinanceSectionsSchema.parse({ modules: { ...MODULES, zatca: true } })).toThrow()
    expect(() => FinanceSectionsSchema.parse({ modules: { ...MODULES, assets: 'yes' } })).toThrow()
    expect(() => FinanceSectionsSchema.parse({ modules: MODULES, revision: 1 })).toThrow()
  })

  it('accepts a patch of some switches with the revision', () => {
    const patch = { modules: { cheques: true }, revision: 3 }
    expect(FinanceSettingsPatchSchema.parse(patch)).toEqual(patch)
    expect(() => FinanceSettingsPatchSchema.parse({ modules: {}, revision: 3 })).toThrow()
    expect(() => FinanceSettingsPatchSchema.parse({ modules: { cheques: true } })).toThrow()
    expect(() => FinanceSettingsPatchSchema.parse({ modules: { zatca: false }, revision: 3 })).toThrow()
    expect(() => FinanceSettingsPatchSchema.parse({ modules: { cheques: 1 }, revision: 3 })).toThrow()
  })

  it('accepts a patch of any policy choice alone, the switches alone or a combination, never none', () => {
    const choice = { statement_locked_lines: 'import_open_lines', revision: 2 }
    expect(FinanceSettingsPatchSchema.parse(choice)).toEqual(choice)
    const depr = { locked_depreciation: 'refuse', revision: 2 }
    expect(FinanceSettingsPatchSchema.parse(depr)).toEqual(depr)
    const bill = { locked_bill_date: 'refuse', revision: 2 }
    expect(FinanceSettingsPatchSchema.parse(bill)).toEqual(bill)
    const scope = { auto_match_scope: 'rules_with_review', revision: 2 }
    expect(FinanceSettingsPatchSchema.parse(scope)).toEqual(scope)
    expect(() => FinanceSettingsPatchSchema.parse({ auto_match_scope: 'always', revision: 2 })).toThrow()
    const both = {
      modules: { cheques: true }, statement_locked_lines: 'refuse_file', locked_depreciation: 'carry_forward', locked_bill_date: 'first_open_period', revision: 2,
    }
    expect(FinanceSettingsPatchSchema.parse(both)).toEqual(both)
    expect(() => FinanceSettingsPatchSchema.parse({ revision: 2 })).toThrow()
    expect(() => FinanceSettingsPatchSchema.parse({ statement_locked_lines: 'skip', revision: 2 })).toThrow()
    expect(() => FinanceSettingsPatchSchema.parse({ locked_depreciation: 'skip', revision: 2 })).toThrow()
    expect(() => FinanceSettingsPatchSchema.parse({ locked_bill_date: 'skip', revision: 2 })).toThrow()
  })

  it('lists the sector presets', () => {
    const list = {
      items: [{ key: 'trading', values: { modules: { cheques: true, multi_currency: true }, cheques_postdated: 'on', policy: { vendor_bill: { segregation: 'creator_cannot_post' } } }, matches: false }],
      total: 1,
    }
    expect(FinanceSettingsPresetListSchema.parse(list)).toEqual(list)
    expect(() => FinanceSettingsPresetListSchema.parse({ ...list, items: [{ ...list.items[0], key: 'retail' }] })).toThrow()
    expect(() => FinanceSettingsPresetListSchema.parse({
      ...list, items: [{ ...list.items[0], values: { modules: {}, approval: 'on' } }],
    })).toThrow()
  })

  it('rejects enabling postdated cheques alongside an explicit cheque module disable', () => {
    const patch = { revision: 1, cheques_postdated: 'on' }
    expect(FinanceSettingsPatchSchema.parse(patch)).toEqual(patch)
    expect(FinanceSettingsPatchSchema.safeParse({ ...patch, modules: { cheques: false } }).error?.issues[0]?.path).toEqual(['cheques_postdated'])
  })

  it('requires core policy rows and recognizes only typed bridge contributions and inheritable choices', () => {
    const own_policy = { policy: POLICY_MAP, payment_posting_mode: 'draft_then_post', approved_invoice_max_age_days: 0 }
    const inheritance = { ...SETTINGS, policy_inherited: true, policy_read_only: true, own_policy, effective_source_revision: 0 }
    expect(FinanceSettingsSchema.parse(inheritance)).toEqual(inheritance)
    const withPayroll = { ...SETTINGS, policy: { ...POLICY_MAP, payroll_entry: POLICY, salary_payment: POLICY, expense_entry: POLICY, expense_payment: POLICY } }
    expect(FinanceSettingsSchema.parse(withPayroll)).toEqual(withPayroll)
    for (const bad of [
      { policy: { ...POLICY_MAP, payment: undefined } }, { policy: { ...POLICY_MAP, custom: POLICY } },
      { policy: { ...POLICY_MAP, customer_invoice: POLICY } },
      { policy: { ...POLICY_MAP, salary_payment: { ...POLICY, invoice_date_on_post: 'keep' } } },
      { own_policy: { ...own_policy, modules: {} } }, { own_policy: undefined },
      { policy_source: { id: 0, name: 'Parent' } }, { policy_source: { ...SETTINGS.policy_source, currency: 'SAR' } },
      { policy_read_only: undefined }, { pending_approval_count: -1 }, { effective_source_revision: -1 },
    ]) expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, ...bad })).toThrow()
  })

  it('accepts all policy selections and the exact scalar and numeric types', () => {
    for (const policy of [
      { segregation: 'off', approval: 'off' }, { segregation: 'creator_cannot_post', approval: 'always', process_id: 8 },
      { segregation: 'create_approve_post', approval: 'above_threshold', threshold: 100.25, process_id: 8 },
    ]) {
      const patch = { revision: 2, modules: { approvals: true }, branch_policy: 'own', confirm_own: true,
        policy: { customer_invoice: { ...policy, invoice_date_on_post: 'set_at_post' } } }
      expect(FinanceSettingsPatchSchema.parse(patch)).toEqual(patch)
    }
    for (const value of [null, 0, 30]) {
      const body = { revision: 1, approved_invoice_max_age_days: value }
      expect(FinanceSettingsPatchSchema.parse(body)).toEqual(body)
    }
    for (const value of [false, -1, 1.5, '30', Infinity, NaN]) {
      expect(() => FinanceSettingsPatchSchema.parse({ revision: 1, approved_invoice_max_age_days: value })).toThrow()
    }
    for (const body of [
      { branch_policy: 'parent' }, { payment_posting_mode: 'draft' }, { policy: {} }, { policy: { entry: {} } },
      { policy: { entry: { threshold: undefined } } }, { policy: { entry: undefined } }, { modules: { approvals: undefined } },
      { policy: { asset: POLICY } }, { policy: { entry: { approval: 'conditional' } } }, { policy: { payment: { segregation: 'on' } } },
      { policy: { customer_invoice: { invoice_date_on_post: 'today' } } }, { policy: { vendor_bill: { invoice_date_on_post: 'keep' } } },
      { policy: { payment: { threshold: -1 } } }, { policy: { payment: { threshold: '0' } } }, { policy: { payment: { threshold: Infinity } } },
      { policy: { payment: { process_id: 0 } } }, { policy: { payment: { process_id: true } } }, { policy: { payment: { process_id: 1.25 } } },
      { policy_source: { id: 1, name: 'Parent' } }, { policy_inherited: false }, { own_policy: null }, { effective_source_revision: 1 },
    ]) expect(() => FinanceSettingsPatchSchema.parse({ revision: 1, ...body })).toThrow()
  })

  it('validates conflicts known from the patch without guessing omitted persisted values', () => {
    const gated = { segregation: 'creator_cannot_post' }
    for (const kind of ['payment', 'salary_payment', 'expense_payment']) {
      const patch = { revision: 1, modules: { approvals: true }, payment_posting_mode: 'immediate', policy: { [kind]: gated } }
      const invalid = FinanceSettingsPatchSchema.safeParse(patch)
      expect(invalid.error?.issues).toEqual(expect.arrayContaining([expect.objectContaining({ path: ['payment_posting_mode'] })]))
      for (const valid of [
        { ...patch, payment_posting_mode: 'draft_then_post' }, { ...patch, modules: { approvals: false } },
        { ...patch, modules: undefined },
      ]) expect(FinanceSettingsPatchSchema.parse(valid)).toEqual(valid)
    }
    for (const [row, path] of [
      [{ segregation: 'create_approve_post', approval: 'off' }, ['policy', 'entry', 'approval']],
      [{ approval: 'always', process_id: null }, ['policy', 'entry', 'process_id']],
      [{ segregation: 'create_approve_post', process_id: null }, ['policy', 'entry', 'process_id']],
    ] as const) {
      const invalid = FinanceSettingsPatchSchema.safeParse({ revision: 1, policy: { entry: row } })
      expect(invalid.error?.issues).toEqual(expect.arrayContaining([expect.objectContaining({ path })]))
    }
    expect(() => FinanceSettingsPatchSchema.parse({ revision: 1, modules: { approvals: false }, policy: { entry: { approval: 'always', process_id: 2 } } })).toThrow()
    expect(() => FinanceSettingsPatchSchema.parse({ revision: 1, branch_policy: 'inherit_parent', confirm_own: true })).toThrow()
    const patch = { revision: 1, policy: { entry: { approval: 'above_threshold' as const } }, effective_source_revision: 0 }
    expect(FinanceSettingsPatchSchema.parse(patch)).toEqual(patch)
    expect(FinanceSettingsPatchSchema.parse({ revision: 1, modules: { approvals: false }, payment_posting_mode: 'draft_then_post', policy: { customer_invoice: { invoice_date_on_post: 'set_at_post' } } }).policy?.customer_invoice?.invoice_date_on_post).toBe('set_at_post')
  })

  it('presets may set vendor segregation, but never review, a process or approval-module activation', () => {
    for (const key of ['services', 'trading', 'contracting', 'import_distribution']) {
      const item = { key, values: { policy: { vendor_bill: { segregation: key === 'services' ? 'off' : 'creator_cannot_post' } } }, matches: false }
      expect(FinanceSettingsPresetListSchema.parse({ items: [item], total: 1 }).items[0]).toEqual(item)
      expect(FinanceSettingsPresetListSchema.parse({ items: [{ ...item, values: {} }], total: 1 }).items[0]?.values).toEqual({})
      for (const values of [
        { modules: { approvals: true } }, { policy: { entry: { segregation: 'off' } } },
        { policy: { vendor_bill: { segregation: 'create_approve_post' } } },
        { policy: { vendor_bill: { segregation: 'off', approval: 'off', process_id: null } } },
        { account_default_credit_limit: 5000 },
        { credit_limit_mode: 'enforce' },
      ]) expect(() => FinanceSettingsPresetListSchema.parse({ items: [{ ...item, values }], total: 1 })).toThrow()
    }
  })

  it('validates credit_limit_mode and account_default_credit_limit on GET, PATCH and presets', () => {
    for (const credit_limit_mode of ['off', 'warn', 'block'] as const) {
      const settings = { ...SETTINGS, credit_limit_mode, account_default_credit_limit: 25000.5 }
      expect(FinanceSettingsSchema.parse(settings)).toEqual(settings)
      const patch = { revision: 2, credit_limit_mode }
      expect(FinanceSettingsPatchSchema.parse(patch)).toEqual(patch)
      const preset = { key: 'trading' as const, values: { credit_limit_mode }, matches: false }
      expect(FinanceSettingsPresetListSchema.parse({ items: [preset], total: 1 }).items[0]).toEqual(preset)
    }
    expect(FinanceSettingsPatchSchema.parse({ revision: 2, account_default_credit_limit: 0 })).toEqual({
      revision: 2,
      account_default_credit_limit: 0,
    })
    expect(FinanceSettingsPatchSchema.parse({ revision: 2, account_default_credit_limit: 999_999_999_999.99 })).toEqual({
      revision: 2,
      account_default_credit_limit: 999_999_999_999.99,
    })
    for (const bad of [
      { credit_limit_mode: 'enforce' },
      { credit_limit_mode: true },
      { credit_limit_mode: null },
      { account_default_credit_limit: -0.01 },
      { account_default_credit_limit: 1e12 },
      { account_default_credit_limit: Number.POSITIVE_INFINITY },
      { account_default_credit_limit: Number.NaN },
      { account_default_credit_limit: '100' },
      { account_default_credit_limit: false },
      { account_default_credit_limit: null },
    ]) {
      expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, ...bad })).toThrow()
      expect(() => FinanceSettingsPatchSchema.parse({ revision: 2, ...bad })).toThrow()
    }
    expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, credit_limit_block: false })).toThrow()
    expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, credit: 100 })).toThrow()
  })

  it('validates credit_open_cheques on GET, PATCH and presets', () => {
    for (const credit_open_cheques of ['count', 'ignore'] as const) {
      const settings = { ...SETTINGS, credit_open_cheques }
      expect(FinanceSettingsSchema.parse(settings)).toEqual(settings)
      const patch = { revision: 2, credit_open_cheques }
      expect(FinanceSettingsPatchSchema.parse(patch)).toEqual(patch)
      const preset = { key: 'trading' as const, values: { credit_limit_mode: 'block' as const, credit_open_cheques }, matches: false }
      expect(FinanceSettingsPresetListSchema.parse({ items: [preset], total: 1 }).items[0]).toEqual(preset)
    }
    for (const bad of [{ credit_open_cheques: 'yes' }, { credit_open_cheques: true }, { credit_open_cheques: null }, { credit_open_cheques: '' }]) {
      expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, ...bad })).toThrow()
      expect(() => FinanceSettingsPatchSchema.parse({ revision: 2, ...bad })).toThrow()
    }
    const { credit_open_cheques: _omitted, ...without } = SETTINGS
    expect(() => FinanceSettingsSchema.parse(without)).toThrow()
  })

  it('validates the payment reminder switch and schedule on GET and PATCH', () => {
    expect([FINANCE_PAYMENT_REMINDER_OFFSET_MIN, FINANCE_PAYMENT_REMINDER_OFFSET_MAX, FINANCE_PAYMENT_REMINDER_MAX_COUNT])
      .toEqual([-30, 90, 6])
    expect(FinancePaymentReminderOffsetsSchema.parse([-30, 0, 90])).toEqual([-30, 0, 90])
    for (const bad of [[], [-31], [91], [1.5], [0, 0], [1, 2, 3, 4, 5, 6, 7]]) {
      expect(() => FinancePaymentReminderOffsetsSchema.parse(bad)).toThrow()
    }
    expect(FinanceSettingsSchema.parse({ ...SETTINGS, payment_reminders_enabled: true }).payment_reminders_enabled).toBe(true)
    expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, payment_reminders_enabled: 'yes' })).toThrow()
    expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, payment_reminder_offsets: [] })).toThrow()
    const { payment_reminder_offsets: _offsets, ...withoutOffsets } = SETTINGS
    expect(() => FinanceSettingsSchema.parse(withoutOffsets)).toThrow()
    const patch = { payment_reminders_enabled: true, payment_reminder_offsets: [-7, 0, 14], revision: 2 }
    expect(FinanceSettingsPatchSchema.parse(patch)).toEqual(patch)
    expect(FinanceSettingsPatchSchema.parse({ payment_reminders_enabled: false, revision: 2 })).toEqual({ payment_reminders_enabled: false, revision: 2 })
    expect(() => FinanceSettingsPatchSchema.parse({ payment_reminder_offsets: [3, 3], revision: 2 })).toThrow()
    expect(() => FinanceSettingsPatchSchema.parse({ payment_reminder_offsets: [120], revision: 2 })).toThrow()
  })
})
