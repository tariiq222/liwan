import { describe, expect, it } from 'vitest'
import {
  InventoryClosingBodySchema,
  InventoryClosingPostSchema,
  InventoryClosingPreviewSchema,
  InventorySettingsPatchSchema,
  InventorySettingsPresetListSchema,
  InventorySettingsSchema,
  InventoryStockAccountsMissingDetailsSchema,
  InventoryValuationInUseDetailsSchema,
  InventoryValuationStateSchema,
} from '../index'

const rejectsExtraKey = (schema: { parse: (value: unknown) => unknown }, value: object) =>
  expect(() => schema.parse({ ...value, unit_cost: 1 })).toThrow()

const LINES = [
  { account: { id: 41, code: '131100', name: 'Stock Valuation' }, debit: 1250, credit: 0 },
  { account: { id: 42, code: '131200', name: 'Stock Variation' }, debit: 0, credit: 1250 },
]
const TOTALS = { debit: 1250, credit: 1250 }
const STATE = {
  valuation: 'periodic', cost_method: 'standard', readiness: { ready: true, missing: [] }, deliveries_enabled: false,
  in_use: { stock_on_hand: 3, open_period_moves: 4 }, closing: { last_date: null, due: true, lines: 2, total_debit: 1250 }, can_close: true,
}
const PREVIEW = { date: '2026-12-19', lines: LINES, totals: TOTALS, digest: 'abc', blockers: [] }

describe('settings keys of the bridge', () => {
  const settings = { negative_stock: 'block', revision: 1, can_manage: true }

  it('are optional on the settings, so a tenant without Finance reads the plain shape', () => {
    expect(InventorySettingsSchema.parse(settings)).toEqual(settings)
    const withKeys = { ...settings, valuation: 'real_time', cost_method: 'fifo', can_manage_valuation: false }
    expect(InventorySettingsSchema.parse(withKeys)).toEqual(withKeys)
    expect(() => InventorySettingsSchema.parse({ ...settings, valuation: 'perpetual' })).toThrow()
    expect(() => InventorySettingsSchema.parse({ ...settings, cost_method: 'lifo' })).toThrow()
  })

  it('patch takes the two values alone with the revision', () => {
    expect(InventorySettingsPatchSchema.parse({ valuation: 'real_time', revision: 3 })).toEqual({ valuation: 'real_time', revision: 3 })
    expect(InventorySettingsPatchSchema.parse({ cost_method: 'average', revision: 3 })).toEqual({ cost_method: 'average', revision: 3 })
    expect(() => InventorySettingsPatchSchema.parse({ can_manage_valuation: true, revision: 3 })).toThrow()
  })

  it('presets may carry the two values', () => {
    const trading = { key: 'trading', values: { negative_stock: 'block', valuation: 'real_time', cost_method: 'average' }, matches: false }
    expect(InventorySettingsPresetListSchema.parse({ items: [trading], total: 1 })).toEqual({ items: [trading], total: 1 })
    const plain = { key: 'services', values: { negative_stock: 'block' }, matches: true }
    expect(InventorySettingsPresetListSchema.parse({ items: [plain], total: 1 }).items).toHaveLength(1)
  })
})

describe('valuation state', () => {
  it('is strict and names what blocks a real-time valuation', () => {
    expect(InventoryValuationStateSchema.parse(STATE)).toEqual(STATE)
    const missing = { ...STATE, readiness: { ready: false, missing: ['stock_journal', 'stock_variation_account'] } }
    expect(InventoryValuationStateSchema.parse(missing)).toEqual(missing)
    expect(() => InventoryValuationStateSchema.parse({ ...STATE, readiness: { ready: false, missing: ['bank'] } })).toThrow()
    expect(() => InventoryValuationStateSchema.parse({ ...STATE, closing: { ...STATE.closing, last_date: '19/12/2026' } })).toThrow()
    rejectsExtraKey(InventoryValuationStateSchema, STATE)
  })
})

describe('closing', () => {
  it('previews the lines with their totals, the digest and the blockers', () => {
    expect(InventoryClosingPreviewSchema.parse(PREVIEW)).toEqual(PREVIEW)
    const blocked = { ...PREVIEW, lines: [], totals: { debit: 0, credit: 0 }, blockers: ['nothing_to_close', 'period_locked'] }
    expect(InventoryClosingPreviewSchema.parse(blocked)).toEqual(blocked)
    expect(() => InventoryClosingPreviewSchema.parse({ ...PREVIEW, blockers: ['busy'] })).toThrow()
    expect(() => InventoryClosingPreviewSchema.parse({ ...PREVIEW, lines: [{ ...LINES[0], debit: -1 }] })).toThrow()
    rejectsExtraKey(InventoryClosingPreviewSchema, PREVIEW)
  })

  it('posts with the digest and the date, which may be left out', () => {
    expect(InventoryClosingBodySchema.parse({ digest: 'abc' })).toEqual({ digest: 'abc' })
    expect(InventoryClosingBodySchema.parse({ date: '2026-12-19', digest: 'abc' })).toEqual({ date: '2026-12-19', digest: 'abc' })
    expect(() => InventoryClosingBodySchema.parse({ date: '2026-12-19' })).toThrow()
    expect(() => InventoryClosingBodySchema.parse({ digest: '' })).toThrow()
  })

  it('answers with the entry and what it booked', () => {
    const posted = { entry: { id: 77, name: 'STJ/2026/00001', date: '2026-12-19' }, lines: LINES, totals: TOTALS }
    expect(InventoryClosingPostSchema.parse(posted)).toEqual(posted)
    expect(() => InventoryClosingPostSchema.parse({ ...posted, entry: { id: 77, name: 'STJ/2026/00001' } })).toThrow()
    rejectsExtraKey(InventoryClosingPostSchema, posted)
  })
})

describe('refusal details', () => {
  it('counts what keeps a valuation from being switched and names the next step', () => {
    const details = { stock_on_hand: 3, open_period_moves: 4, unclosed_companies: 1, next_step: 'stock_closing' }
    expect(InventoryValuationInUseDetailsSchema.parse(details)).toEqual(details)
    expect(() => InventoryValuationInUseDetailsSchema.parse({ ...details, next_step: 'support' })).toThrow()
    rejectsExtraKey(InventoryValuationInUseDetailsSchema, details)
  })

  it('lists the stock accounts the chart lacks', () => {
    expect(InventoryStockAccountsMissingDetailsSchema.parse({ missing: ['stock_valuation_account'] })).toEqual({ missing: ['stock_valuation_account'] })
    expect(() => InventoryStockAccountsMissingDetailsSchema.parse({ missing: [] })).toThrow()
  })
})
