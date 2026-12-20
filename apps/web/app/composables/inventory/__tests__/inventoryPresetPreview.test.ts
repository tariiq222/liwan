import { describe, expect, it } from 'vitest'
import type { InventorySettings, InventorySettingsPreset } from '@liwan/contracts'
import { inventoryPresetChanges, inventoryPresetPatch, PRESET_KEY_NAMESPACE } from '../inventoryPresetPreview'
import { formatQuantity, formatQuantityWithUnit } from '../inventoryFormat'

const settings: InventorySettings = { negative_stock: 'block', revision: 4, can_manage: true }
const contracting: InventorySettingsPreset = { key: 'contracting', values: { negative_stock: 'allow' }, matches: false }
const trading: InventorySettingsPreset = { key: 'trading', values: { negative_stock: 'block' }, matches: true }

describe('inventory presets', () => {
  it('lists the settings a preset would change and nothing when the settings already match', () => {
    expect(inventoryPresetChanges(contracting, settings)).toEqual([{ key: 'negative_stock', from: 'block', to: 'allow' }])
    expect(inventoryPresetChanges(trading, settings)).toEqual([])
  })

  it('applies a preset as a settings write carrying the revision the page read', () => {
    expect(inventoryPresetPatch(contracting, settings)).toEqual({ negative_stock: 'allow', revision: 4 })
    expect(inventoryPresetPatch(trading, settings)).toEqual({ revision: 4 })
  })
})

describe('inventory presets with valuation', () => {
  const withFinance: InventorySettings = { ...settings, valuation: 'periodic', cost_method: 'standard', can_manage_valuation: true }
  const trading: InventorySettingsPreset = { key: 'trading', values: { negative_stock: 'block', valuation: 'real_time', cost_method: 'average' }, matches: false }

  it('lists the valuation keys it would change next to the negative-stock policy', () => {
    expect(inventoryPresetChanges(trading, withFinance)).toEqual([
      { key: 'valuation', from: 'periodic', to: 'real_time' }, { key: 'cost_method', from: 'standard', to: 'average' },
    ])
    expect(inventoryPresetPatch(trading, withFinance)).toEqual({ valuation: 'real_time', cost_method: 'average', revision: 4 })
  })

  it('leaves out the valuation keys when the settings carry none (a tenant without Finance)', () => {
    expect(inventoryPresetChanges(trading, settings)).toEqual([])
    expect(inventoryPresetPatch(trading, settings)).toEqual({ revision: 4 })
  })

  it('names the locale branch of every key it can change', () => {
    expect(PRESET_KEY_NAMESPACE).toEqual({ negative_stock: 'negativeStock', valuation: 'valuation', cost_method: 'costMethod' })
  })
})

describe('quantity format', () => {
  it('uses Latin digits and at most three decimals', () => {
    expect(formatQuantity(1234.5678)).toBe('1,234.568')
    expect(formatQuantity(-2)).toBe('-2')
    expect(formatQuantity(null)).toBe('')
    expect(formatQuantityWithUnit(3, 'قطعة')).toBe('3 قطعة')
    expect(formatQuantityWithUnit(3, null)).toBe('3')
  })
})
