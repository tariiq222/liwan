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
const SETTINGS = { modules: MODULES, statement_locked_lines: 'refuse_file', can_manage: true, revision: 1 }

describe('finance settings contract', () => {
  it('carries the seven module switches, the locked-lines choice and nothing else', () => {
    expect(FINANCE_MODULE_KEYS).toEqual(Object.keys(MODULES))
    expect(FinanceSettingsSchema.parse(SETTINGS)).toEqual(SETTINGS)
    expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, modules: { ...MODULES, zatca: true } })).toThrow()
    expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, modules: { ...MODULES, assets: 'yes' } })).toThrow()
    expect(() => FinanceSettingsSchema.parse({ ...SETTINGS, statement_locked_lines: 'import_all' })).toThrow()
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

  it('accepts a patch of the locked-lines choice alone, the switches alone or both, never neither', () => {
    const choice = { statement_locked_lines: 'import_open_lines', revision: 2 }
    expect(FinanceSettingsPatchSchema.parse(choice)).toEqual(choice)
    const both = { modules: { cheques: true }, statement_locked_lines: 'refuse_file', revision: 2 }
    expect(FinanceSettingsPatchSchema.parse(both)).toEqual(both)
    expect(() => FinanceSettingsPatchSchema.parse({ revision: 2 })).toThrow()
    expect(() => FinanceSettingsPatchSchema.parse({ statement_locked_lines: 'skip', revision: 2 })).toThrow()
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
