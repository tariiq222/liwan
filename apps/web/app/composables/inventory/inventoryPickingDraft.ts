import type { DraftLine } from './inventoryLines'
import { INVENTORY_LIMITS, type InventoryPickingCreate, type InventoryPickingDetail, type InventoryPickingDoneLine, type InventoryPickingValidate } from '@liwan/contracts'

/** Whether every line carries a quantity above zero and below the server's limit, and the lines are at least one and at most the limit. */
export function draftLinesValid(lines: readonly DraftLine[]): boolean {
  return lines.length > 0 && lines.length <= INVENTORY_LIMITS.pickingLines
    && lines.every(line => line.quantity !== null && line.quantity > 0 && line.quantity <= INVENTORY_LIMITS.quantity)
}

export interface TransferDraft { sourceId: number | null; destinationId: number | null; scheduledDate: string | null; note: string; lines: readonly DraftLine[] }

/** Whether the transfer form may be sent: two different places and valid lines. */
export function transferDraftValid(draft: TransferDraft): boolean {
  return !!draft.sourceId && !!draft.destinationId && draft.sourceId !== draft.destinationId && draftLinesValid(draft.lines)
}

/** The create body of a transfer; an empty date or note is left out. */
export function transferBody(draft: TransferDraft): InventoryPickingCreate {
  const note = draft.note.trim()
  return {
    source_location_id: draft.sourceId as number,
    destination_location_id: draft.destinationId as number,
    ...(draft.scheduledDate ? { scheduled_date: draft.scheduledDate } : {}),
    ...(note ? { note } : {}),
    lines: draft.lines.map(line => ({ product_id: line.productId, quantity: line.quantity as number })),
  }
}

/** The done quantity typed per line id of the picking being validated (null while the field is empty). */
export type DoneQuantities = Record<number, number | null>

/** What each line starts at: what is reserved, or the whole demand when nothing is reserved. */
export function initialDone(lines: InventoryPickingDetail['lines']): DoneQuantities {
  return Object.fromEntries(lines.map(line => [line.id, line.reserved > 0 ? line.reserved : line.demand]))
}

/**
 * The validate body: `{}` when every line is done as reserved (the server's default), else the typed done quantities.
 * A line done for less than its demand leaves a backorder for the rest.
 */
export function validateBody(lines: InventoryPickingDetail['lines'], done: DoneQuantities): InventoryPickingValidate {
  const typed: InventoryPickingDoneLine[] = lines.map(line => ({ line_id: line.id, quantity: done[line.id] ?? 0 }))
  const asReserved = lines.every(line => (done[line.id] ?? 0) === (line.reserved > 0 ? line.reserved : line.demand) && line.reserved > 0)
  return asReserved ? {} : { lines: typed }
}

/** How many lines the validation would leave partly or wholly undone (they go to a backorder). */
export function shortLineCount(lines: InventoryPickingDetail['lines'], done: DoneQuantities): number {
  return lines.filter(line => (done[line.id] ?? 0) < line.demand).length
}

/** Whether the typed quantities are acceptable: none empty, negative or above the demand, and at least one above zero. */
export function doneValid(lines: InventoryPickingDetail['lines'], done: DoneQuantities): boolean {
  const values = lines.map(line => done[line.id])
  return values.every((value, index) => value !== null && value !== undefined && value >= 0 && value <= lines[index]!.demand) && values.some(value => (value ?? 0) > 0)
}
