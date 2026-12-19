import type { DraftLine } from './inventoryLines'
import { INVENTORY_LIMITS, type InventoryAdjustmentCreate, type InventoryScrapCreate } from '@liwan/contracts'

export interface CountDraft { locationId: number | null; note: string; lines: readonly DraftLine[] }

/** A count needs a place, at least one line (at most the server's limit), and every line counted (zero or more). */
export function countDraftValid(draft: CountDraft): boolean {
  return !!draft.locationId
    && draft.lines.length > 0 && draft.lines.length <= INVENTORY_LIMITS.adjustmentLines
    && draft.lines.every(line => line.quantity !== null && line.quantity >= 0 && line.quantity <= INVENTORY_LIMITS.quantity)
}

export function countBody(draft: CountDraft): InventoryAdjustmentCreate {
  const note = draft.note.trim()
  return {
    location_id: draft.locationId as number,
    ...(note ? { note } : {}),
    lines: draft.lines.map(line => ({ product_id: line.productId, count: line.quantity as number })),
  }
}

export interface ScrapDraft { productId: number | null; locationId: number | null; quantity: number | null; reason: string }

export function scrapDraftValid(draft: ScrapDraft): boolean {
  return !!draft.productId && !!draft.locationId && draft.quantity !== null && draft.quantity > 0 && draft.quantity <= INVENTORY_LIMITS.quantity
}

export function scrapBody(draft: ScrapDraft): InventoryScrapCreate {
  const reason = draft.reason.trim()
  return {
    product_id: draft.productId as number,
    location_id: draft.locationId as number,
    quantity: draft.quantity as number,
    ...(reason ? { reason } : {}),
  }
}
