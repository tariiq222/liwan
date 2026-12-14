import { describe, expect, it } from 'vitest'
import type { FinanceSettings, FinanceSettingsPreset } from '@liwan/contracts'
import { FinanceSettingsPresetListSchema, FinanceSettingsSchema } from '@liwan/contracts'
import { financePresetChanges, financePresetPatch, financeSectionsOf, financeSettingsKey } from '../useFinanceSettings'

const modules = { assets: true, budgets: false, analytic: false, multi_currency: false, recurring: false, cheques: false, approvals: false }
const settings: FinanceSettings = { modules, statement_locked_lines: 'refuse_file', can_manage: true, revision: 4 }
const services: FinanceSettingsPreset = { key: 'services', values: { modules: { assets: false, budgets: true } }, matches: false }

describe('finance settings', () => {
  it('reads the contract shapes the server sends', () => {
    expect(FinanceSettingsSchema.parse(settings).revision).toBe(4)
    expect(FinanceSettingsSchema.parse(settings).statement_locked_lines).toBe('refuse_file')
    expect(FinanceSettingsPresetListSchema.parse({ items: [services], total: 1 }).items[0]!.key).toBe('services')
  })

  it('publishes every switch to the identity as finance.<module>', () => {
    expect(financeSectionsOf(modules)).toEqual({
      'finance.assets': true, 'finance.budgets': false, 'finance.analytic': false, 'finance.multi_currency': false,
      'finance.recurring': false, 'finance.cheques': false, 'finance.approvals': false,
    })
  })

  it('applies a preset as its own values at the revision the screen holds', () => {
    expect(financePresetPatch(services, settings)).toEqual({ modules: { assets: false, budgets: true }, revision: 4 })
  })

  it('lists only the switches a preset would change', () => {
    expect(financePresetChanges(services, settings)).toEqual([
      { key: 'assets', from: true, to: false },
      { key: 'budgets', from: false, to: true },
    ])
    expect(financePresetChanges({ ...services, values: { modules: { assets: true } } }, settings)).toEqual([])
  })

  it('keeps the settings cache under the finance prefix the write invalidations reach', () => {
    expect(financeSettingsKey.slice(0, 1)).toEqual(['finance'])
  })
})
