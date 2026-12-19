import type { PurchaseOrder, PurchaseReceive } from '@liwan/contracts'
import { PURCHASE_LIMITS } from '@liwan/contracts'
import { parseDecimal } from '../../components/shared/form/lineEditor'

/** One line of the receive panel: how much is still to receive and the quantity typed for this receipt. */
export interface PurchaseReceiveLineDraft { lineId: number; productName: string; unit: string | null; ordered: number; received: number; remaining: number; quantity: string }

const round = (value: number) => Math.round(value * 1_000_000) / 1_000_000

/** The lines that still have something to receive, each starting at its whole remainder (the common case is a full receipt). */
export function receiveDraftFor(order: PurchaseOrder): PurchaseReceiveLineDraft[] {
  return order.lines
    .map(line => ({ lineId: line.id, productName: line.product.name, unit: line.unit, ordered: line.quantity, received: line.received_quantity, remaining: round(line.quantity - line.received_quantity) }))
    .filter(line => line.remaining > 0)
    .map(line => ({ ...line, quantity: String(line.remaining) }))
}

export type PurchaseReceiveProblem = 'quantity'

/** A line is wrong when its quantity is not a number from zero to what is still to receive; zero leaves the line out. */
export function receiveLineProblem(line: PurchaseReceiveLineDraft): PurchaseReceiveProblem | null {
  const quantity = parseDecimal(line.quantity)
  return Number.isFinite(quantity) && quantity >= 0 && quantity <= line.remaining && quantity <= PURCHASE_LIMITS.quantity ? null : 'quantity'
}

export interface PurchaseReceiveErrors { lines: Array<PurchaseReceiveProblem | null>; nothing: boolean }

export function validateReceive(lines: PurchaseReceiveLineDraft[]): PurchaseReceiveErrors {
  const problems = lines.map(receiveLineProblem)
  const nothing = !problems.some(Boolean) && !lines.some(line => parseDecimal(line.quantity) > 0)
  return { lines: problems, nothing }
}

export const hasReceiveErrors = (errors: PurchaseReceiveErrors) => errors.nothing || errors.lines.some(Boolean)

/** The body of a receipt: only the lines with a quantity above zero, with the revision that was read. */
export function receiveBody(order: PurchaseOrder, lines: PurchaseReceiveLineDraft[]): PurchaseReceive {
  return {
    lines: lines.filter(line => parseDecimal(line.quantity) > 0).map(line => ({ line_id: line.lineId, quantity: parseDecimal(line.quantity) })),
    revision: order.revision,
  }
}
