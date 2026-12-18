import { describe, expect, it } from 'vitest'
import type { InventorySettings, InventorySettingsPreset } from '@liwan/contracts'
import { inventoryPresetChanges, inventoryPresetPatch } from '../inventoryPresetPreview'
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

describe('quantity format', () => {
  it('uses Latin digits and at most three decimals', () => {
    expect(formatQuantity(1234.5678)).toBe('1,234.568')
    expect(formatQuantity(-2)).toBe('-2')
    expect(formatQuantity(null)).toBe('')
    expect(formatQuantityWithUnit(3, 'قطعة')).toBe('3 قطعة')
    expect(formatQuantityWithUnit(3, null)).toBe('3')
  })
})
