import { MeSchema, type InventoryClosingPreview, type InventorySettings, type InventoryValuationState } from '@liwan/contracts'
import { me } from '../fixtures/pmo'

// The wire shapes the inventory valuation stories share: the settings of a tenant with Finance, the valuation state and the
// closing preview of a trading company that holds stock and has a closing due.
export const meWith = (capabilities: string[]) => MeSchema.parse({ ...me, capabilities, home_capabilities: capabilities })

export const inventorySettingsWithValuation: InventorySettings = {
  negative_stock: 'block', revision: 3, can_manage: true, valuation: 'periodic', cost_method: 'standard', can_manage_valuation: true,
}

export const valuationState: InventoryValuationState = {
  valuation: 'periodic', cost_method: 'standard', readiness: { ready: true, missing: [] }, deliveries_enabled: true,
  in_use: { stock_on_hand: 12, open_period_moves: 38 }, closing: { last_date: '2026-11-30', due: true, lines: 2, total_debit: 18450 }, can_close: true,
}

const lines = [
  { account: { id: 41, code: '131100', name: 'تقييم المخزون' }, debit: 18450, credit: 0 },
  { account: { id: 42, code: '131200', name: 'فروقات المخزون' }, debit: 0, credit: 18450 },
]
export const closingPreview: InventoryClosingPreview = {
  date: '2026-12-19', lines, totals: { debit: 18450, credit: 18450 }, digest: '7b0d3f5a1c9e4d2a8f6b3c1e0a9d7f5b', blockers: [],
}
