import type { InventoryMoveState, InventoryPickingState } from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'

const QUANTITY = new Intl.NumberFormat('en', { maximumFractionDigits: 3, useGrouping: true })

/** A stock quantity with Latin digits and at most three decimals; a missing value is an empty string. */
export function formatQuantity(value: number | null | undefined): string {
  return value == null || !Number.isFinite(value) ? '' : QUANTITY.format(value)
}

const MONEY = new Intl.NumberFormat('en', { minimumFractionDigits: 2, maximumFractionDigits: 2, useGrouping: true })

/** A closing amount in the company currency with Latin digits and two decimals; the currency itself is the company's and is not drawn. */
export function formatClosingAmount(value: number | null | undefined): string {
  return value == null || !Number.isFinite(value) ? '' : MONEY.format(value)
}

/** The unit after a quantity ("12 قطعة"); the quantity alone when the product has no unit. */
export function formatQuantityWithUnit(value: number, unit: string | null): string {
  return unit ? `${formatQuantity(value)} ${unit}` : formatQuantity(value)
}

export const PICKING_STATE_TONE: Record<InventoryPickingState, StatusTone> = {
  draft: 'neutral', waiting: 'warning', confirmed: 'info', assigned: 'info', done: 'success', cancelled: 'destructive',
}

export const MOVE_STATE_TONE: Record<InventoryMoveState, StatusTone> = {
  draft: 'neutral', waiting: 'warning', confirmed: 'info', partially_available: 'warning', assigned: 'info', done: 'success', cancelled: 'destructive',
}
