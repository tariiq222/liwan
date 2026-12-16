import { describe, expect, it } from 'vitest'
import {
  FINANCE_MODULE_KEYS,
  FinanceSectionsSchema,
  FinanceSettingsPatchSchema,
  FinanceSettingsPresetListSchema,
  FinanceSettingsSchema,
} from '..'

const MODULES = {
  assets: true, budgets: true, analytic: true, multi_currency: true, recurring: false, cheques: false, approvals: false,
}
const SETTINGS = {
  modules: MODULES,
  statement_locked_lines: 'refuse_file',
  locked_depreciation: 'carry_forward',
  locked_bill_date: 'first_open_period',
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
      items: [{ key: 'trading', values: { modules: { cheques: true, multi_currency: true } }, matches: false }],
      total: 1,
    }
    expect(FinanceSettingsPresetListSchema.parse(list)).toEqual(list)
    expect(() => FinanceSettingsPresetListSchema.parse({ ...list, items: [{ ...list.items[0], key: 'retail' }] })).toThrow()
    expect(() => FinanceSettingsPresetListSchema.parse({
      ...list, items: [{ ...list.items[0], values: { modules: {}, approval: 'on' } }],
    })).toThrow()
  })
})
