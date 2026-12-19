import { PURCHASE_LIMITS, type PurchaseOrder, type PurchaseOrderCreate, type PurchaseOrderLineInput, type PurchaseOrderPatch } from '@liwan/contracts'
import { parseDecimal, type LineEditorLine, type LineEditorProduct } from '../../components/shared/form/lineEditor'

/**
 * One line of the editor. Numbers stay strings until they are validated. `priceUnit` is blank while the line takes the
 * product's purchase price on the server (the pick price of a product is its selling price and is never used here).
 * A purchase line has no discount: `discount` only satisfies the shared editor's line shape.
 */
export interface PurchaseLineDraft extends LineEditorLine {
  id: number | null
  unit: string | null
  priceUnit: string
}

export interface PurchaseOrderDraft {
  vendorId: number | null
  vendorName: string
  expectedDate: string | null
  vendorReference: string
  note: string
  lines: PurchaseLineDraft[]
}

export type PurchaseLineProblem = 'product' | 'quantity' | 'priceUnit'
export interface PurchaseDraftErrors { vendor: boolean; noLines: boolean; lines: Array<Partial<Record<PurchaseLineProblem, true>>> }

let nextKey = 1

export function newPurchaseLine(): PurchaseLineDraft {
  return { key: nextKey++, id: null, productId: null, productName: '', unit: null, name: '', quantity: '1', discount: '0', priceUnit: '' }
}

export function emptyPurchaseDraft(): PurchaseOrderDraft {
  return { vendorId: null, vendorName: '', expectedDate: null, vendorReference: '', note: '', lines: [newPurchaseLine()] }
}

/** The editor state of a saved order. */
export function purchaseDraftFromOrder(order: PurchaseOrder): PurchaseOrderDraft {
  return {
    vendorId: order.vendor.id,
    vendorName: order.vendor.name,
    expectedDate: order.expected_date,
    vendorReference: order.vendor_reference ?? '',
    note: order.note,
    lines: order.lines.map(line => ({
      key: nextKey++,
      id: line.id,
      productId: line.product.id,
      productName: line.product.name,
      unit: line.unit,
      name: line.description,
      quantity: String(line.quantity),
      discount: '0',
      priceUnit: String(line.unit_price),
    })),
  }
}

/** The line after the user picked a product (or dropped it): a new product is a new line, priced by the server. */
export function purchaseLineWithProduct(line: PurchaseLineDraft, product: LineEditorProduct | null): PurchaseLineDraft {
  return { ...line, id: null, productId: product?.id ?? null, productName: product?.name ?? '', unit: null, priceUnit: '' }
}

/** What is wrong with one line: a product, a quantity above zero and within the limit, a price that is blank or not negative. */
export function purchaseLineProblems(line: PurchaseLineDraft): Partial<Record<PurchaseLineProblem, true>> {
  const quantity = parseDecimal(line.quantity)
  const price = line.priceUnit.trim() === '' ? 0 : parseDecimal(line.priceUnit)
  return {
    ...(line.productId ? {} : { product: true as const }),
    ...(Number.isFinite(quantity) && quantity > 0 && quantity <= PURCHASE_LIMITS.quantity ? {} : { quantity: true as const }),
    ...(Number.isFinite(price) && price >= 0 ? {} : { priceUnit: true as const }),
  }
}

export function validatePurchaseDraft(draft: PurchaseOrderDraft): PurchaseDraftErrors {
  return { vendor: !draft.vendorId, noLines: !draft.lines.length, lines: draft.lines.map(purchaseLineProblems) }
}

export function hasPurchaseDraftErrors(errors: PurchaseDraftErrors): boolean {
  return errors.vendor || errors.noLines || errors.lines.some(line => Object.keys(line).length > 0)
}

/** The body of one line: its product and quantity, and the price only when one was typed. No tax and no discount. */
export function purchaseLinePayload(line: PurchaseLineDraft): PurchaseOrderLineInput {
  const typedPrice = line.priceUnit.trim() === '' ? {} : { unit_price: parseDecimal(line.priceUnit) }
  return { ...(line.id ? { id: line.id } : {}), product_id: line.productId!, quantity: parseDecimal(line.quantity), ...typedPrice }
}

/** The create body: an empty date, reference and note are left out, so the server applies its defaults. */
export function purchaseCreateBody(draft: PurchaseOrderDraft): PurchaseOrderCreate {
  return {
    vendor_id: draft.vendorId!,
    ...(draft.expectedDate ? { expected_date: draft.expectedDate } : {}),
    ...(draft.vendorReference.trim() ? { vendor_reference: draft.vendorReference.trim() } : {}),
    ...(draft.note.trim() ? { note: draft.note.trim() } : {}),
    lines: draft.lines.map(purchaseLinePayload),
  }
}

/** The edit body: the header and the whole list of lines, which replaces the saved one, with the revision that was read. */
export function purchasePatchBody(order: PurchaseOrder, draft: PurchaseOrderDraft): PurchaseOrderPatch {
  return {
    vendor_id: draft.vendorId!,
    expected_date: draft.expectedDate,
    vendor_reference: draft.vendorReference.trim() || null,
    note: draft.note.trim(),
    lines: draft.lines.map(purchaseLinePayload),
    revision: order.revision,
  }
}

/** The amount of a line as typed, shown only once its price is typed; the saved amount is the server's. */
export function purchaseLineAmount(line: Pick<PurchaseLineDraft, 'quantity' | 'priceUnit'>): number | null {
  const quantity = parseDecimal(line.quantity)
  const price = parseDecimal(line.priceUnit)
  return Number.isFinite(quantity) && Number.isFinite(price) ? Math.round(quantity * price * 100) / 100 : null
}

/** The draft without the editor's own keys, to tell an edit from the saved state. */
export function purchaseDraftSnapshot(draft: PurchaseOrderDraft): string {
  return JSON.stringify({ ...draft, lines: draft.lines.map(({ key: _key, ...line }) => line) })
}
