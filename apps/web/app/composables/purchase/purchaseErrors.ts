interface Refusal { status?: number; code?: string; field?: string }

/** The header fields of the order form a 422 can name. */
export type PurchaseOrderField = 'vendor_id' | 'expected_date' | 'vendor_reference' | 'note' | 'lines'
/** The fields of one line a refusal can name, as `lines.<index>.<field>`. */
export type PurchaseLineField = 'product_id' | 'description' | 'quantity' | 'unit_price'

export type PurchaseFieldRef = { kind: 'order'; field: PurchaseOrderField } | { kind: 'line'; index: number; field: PurchaseLineField }

const ORDER_FIELDS: readonly string[] = ['vendor_id', 'expected_date', 'vendor_reference', 'note', 'lines'] satisfies readonly PurchaseOrderField[]
const LINE_FIELDS: readonly string[] = ['product_id', 'description', 'quantity', 'unit_price'] satisfies readonly PurchaseLineField[]
const LINE_PATH = /^lines\.(\d+)\.(\w+)$/

/** A refusal's `field` read as a header field or a line field; null for any other field. */
export function purchaseFieldRef(field: string | undefined): PurchaseFieldRef | null {
  if (!field) return null
  if (ORDER_FIELDS.includes(field)) return { kind: 'order', field: field as PurchaseOrderField }
  const line = LINE_PATH.exec(field)
  if (line && LINE_FIELDS.includes(line[2]!)) return { kind: 'line', index: Number(line[1]), field: line[2] as PurchaseLineField }
  return null
}

/** The form field a refusal that names one belongs to (a 422, or a refused product or vendor); null for any other. */
export function purchaseFormField(error: unknown): PurchaseFieldRef | null {
  const failure = error as Refusal | null
  return failure?.status === 422 ? purchaseFieldRef(failure.field) : null
}

/** The codes the purchase screens explain in their own words, each under `purchase.errors.<code>`. */
export const PURCHASE_REFUSAL_CODES = [
  'forbidden', 'not_found', 'conflict',
  'approval_required', 'approval_stale', 'approval_frozen', 'approval_process_missing', 'approval_branches_unverified',
  'invalid_state', 'over_receipt', 'already_received', 'has_bills',
  'product_not_purchasable', 'vendor_unavailable', 'pdf_unavailable',
] as const

/** The locale key of a refusal the purchase screens explain in their own words; null for one the generic message covers. */
export function purchaseRefusalKey(error: unknown): string | null {
  const code = (error as Refusal | null)?.code
  return code && (PURCHASE_REFUSAL_CODES as readonly string[]).includes(code) ? `purchase.errors.${code}` : null
}
