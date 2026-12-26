import { z } from 'zod'
import { ApiErrorSchema } from '../common/error'
import { PersonRefSchema } from '../common/person'

// liwan_purchase: purchase orders on purchase.order, from draft to one-step receiving. Field for field with
// odoo-addons/liwan_purchase/serializers. The wire never carries a tax or a discount into a write: totals are untaxed
// (VAT is decided on the vendor bill), and an omitted unit price takes the product's purchase price on the server.

const Id = z.number().int().positive()
const RefSchema = z.object({ id: Id, name: z.string() }).strict()
const Amount = z.number()
const IsoDay = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)
const Revision = z.number().int().positive()
const Total = z.number().int().nonnegative()

export const PURCHASE_LIMITS = {
  note: 10_000, lineName: 2000, vendorReference: 120, comment: 1000, quantity: 1_000_000,
} as const

export const PurchaseOrderStateSchema = z.enum(['draft', 'pending_approval', 'approved', 'confirmed', 'cancelled'])
/** What was received of the goods lines: nothing expected, receipts expected, some, or all. */
export const PurchaseReceiptStatusSchema = z.enum(['none', 'pending', 'partial', 'full'])
export const PurchaseBillingStatusSchema = z.enum(['none', 'to_bill', 'billed'])
/** How a receipt of the order stands: waiting for the goods, received, or cancelled. */
export const PurchaseReceiptStateSchema = z.enum(['expected', 'received', 'cancelled'])
/** The state of the approval request of an order, null while the order never went to approval. */
export const PurchaseApprovalStateSchema = z.enum(['draft', 'pending', 'returned', 'rejected', 'withdrawn', 'done'])
export const PurchaseApprovalDecisionSchema = z.enum(['approved', 'rejected'])

/** The `code` of a 4xx or 503 answer of these routes. */
export const PURCHASE_ERROR_CODES = [
  'forbidden', 'not_found', 'conflict', 'invalid',
  'approval_required', 'approval_stale', 'approval_frozen', 'approval_process_missing', 'approval_branches_unverified', 'process_in_use',
  'invalid_state', 'over_receipt', 'already_received', 'has_bills',
  'product_not_purchasable', 'vendor_unavailable', 'pdf_unavailable',
] as const
export const PurchaseErrorCodeSchema = z.enum(PURCHASE_ERROR_CODES)
export const PurchaseErrorSchema = ApiErrorSchema.extend({ code: PurchaseErrorCodeSchema }).strict()

export const PurchaseCurrencySchema = z.object({ id: Id, name: z.string().min(1), symbol: z.string() }).strict()

/** A line as saved: product lines only. `unit` is the product's unit of measure. */
export const PurchaseOrderLineSchema = z.object({
  id: Id,
  product: RefSchema,
  description: z.string(),
  quantity: z.number(),
  unit: z.string().nullable(),
  unit_price: Amount,
  subtotal: Amount,
  received_quantity: z.number(),
  billed_quantity: z.number(),
}).strict()

/** A receipt of the order, derived from its stock picking; absent for service lines, which have none. */
export const PurchaseReceiptSchema = z.object({
  id: Id,
  name: z.string().min(1),
  state: PurchaseReceiptStateSchema,
  // When the goods were received; null while expected or cancelled.
  received_at: z.string().nullable(),
}).strict()

/** What the caller may do with the order now; the record page shows exactly these. */
export const PurchaseOrderActionsSchema = z.object({
  edit: z.boolean(),
  submit_approval: z.boolean(),
  withdraw_approval: z.boolean(),
  approve: z.boolean(),
  reject: z.boolean(),
  confirm: z.boolean(),
  cancel: z.boolean(),
  receive: z.boolean(),
}).strict()

/** The approval gate of one order: whether this order needs one, where its request stands and the last decision. */
export const PurchaseOrderApprovalSchema = z.object({
  required: z.boolean(),
  state: PurchaseApprovalStateSchema.nullable(),
  request_id: Id.nullable(),
  last_decision: z.object({
    decision: PurchaseApprovalDecisionSchema,
    // A rejection always carries its comment; an approval may not.
    comment: z.string().nullable(),
    decided_by: PersonRefSchema,
    decided_at: z.string().min(1),
  }).strict().nullable(),
}).strict()

const SummaryFields = {
  id: Id,
  number: z.string().min(1),
  state: PurchaseOrderStateSchema,
  vendor: RefSchema,
  currency: PurchaseCurrencySchema,
  order_date: z.string().min(1),
  expected_date: IsoDay.nullable(),
  vendor_reference: z.string().nullable(),
  amount_untaxed: Amount,
  amount_total: Amount,
  receipt_status: PurchaseReceiptStatusSchema,
  billing_status: PurchaseBillingStatusSchema,
}

export const PurchaseOrderListItemSchema = z.object(SummaryFields).strict()

export const PurchaseOrderSchema = z.object({
  ...SummaryFields,
  note: z.string(),
  lines: z.array(PurchaseOrderLineSchema),
  receipts: z.array(PurchaseReceiptSchema),
  approval: PurchaseOrderApprovalSchema,
  actions: PurchaseOrderActionsSchema,
  revision: Revision,
}).strict()

export const PurchaseOrderListSchema = z.object({
  items: z.array(PurchaseOrderListItemSchema),
  total: Total,
}).strict()

/** One line of a write. An omitted `unit_price` takes the product's price; an omitted `id` adds a line. */
export const PurchaseOrderLineInputSchema = z.object({
  id: Id.optional(),
  product_id: Id,
  description: z.string().max(PURCHASE_LIMITS.lineName).optional(),
  quantity: z.number().positive().max(PURCHASE_LIMITS.quantity),
  unit_price: z.number().nonnegative().optional(),
}).strict()

const WriteFields = {
  currency_id: Id.optional(),
  expected_date: IsoDay.nullable().optional(),
  vendor_reference: z.string().max(PURCHASE_LIMITS.vendorReference).nullable().optional(),
  note: z.string().max(PURCHASE_LIMITS.note).optional(),
  // The whole list in order: a line left out is removed.
  lines: z.array(PurchaseOrderLineInputSchema).optional(),
}

export const PurchaseOrderCreateSchema = z.object({ vendor_id: Id, ...WriteFields }).strict()

/** `PATCH /purchase/orders/{id}` (a draft only): the fields to change and the revision read. */
export const PurchaseOrderPatchSchema = z.object({ vendor_id: Id.optional(), ...WriteFields, revision: Revision }).strict()
  .refine(patch => Object.keys(patch).some(key => key !== 'revision'), { message: 'nothing to change' })

/** The body of submit-approval, approval/withdraw, approval/approve, confirm and cancel: the revision the caller read. */
export const PurchaseOrderActionSchema = z.object({ revision: Revision }).strict()

/** `POST /purchase/orders/{id}/approval/reject`: the reason is required and is shown to the creator. */
export const PurchaseOrderRejectSchema = z.object({
  revision: Revision,
  comment: z.string().trim().min(1).max(PURCHASE_LIMITS.comment),
}).strict()

export const PurchaseReceiveLineSchema = z.object({ line_id: Id, quantity: z.number().positive().max(PURCHASE_LIMITS.quantity) }).strict()

/** `POST /purchase/orders/{id}/receive`: the quantity received per line, each at most what is still to receive. */
export const PurchaseReceiveSchema = z.object({
  lines: z.array(PurchaseReceiveLineSchema).min(1),
  revision: Revision,
}).strict().refine(body => new Set(body.lines.map(line => line.line_id)).size === body.lines.length, { path: ['lines'], message: 'a line is received once' })

export type PurchaseOrderState = z.infer<typeof PurchaseOrderStateSchema>
export type PurchaseReceiptStatus = z.infer<typeof PurchaseReceiptStatusSchema>
export type PurchaseBillingStatus = z.infer<typeof PurchaseBillingStatusSchema>
export type PurchaseReceiptState = z.infer<typeof PurchaseReceiptStateSchema>
export type PurchaseApprovalState = z.infer<typeof PurchaseApprovalStateSchema>
export type PurchaseApprovalDecision = z.infer<typeof PurchaseApprovalDecisionSchema>
export type PurchaseErrorCode = z.infer<typeof PurchaseErrorCodeSchema>
export type PurchaseError = z.infer<typeof PurchaseErrorSchema>
export type PurchaseCurrency = z.infer<typeof PurchaseCurrencySchema>
export type PurchaseOrderLine = z.infer<typeof PurchaseOrderLineSchema>
export type PurchaseReceipt = z.infer<typeof PurchaseReceiptSchema>
export type PurchaseOrderActions = z.infer<typeof PurchaseOrderActionsSchema>
export type PurchaseOrderApproval = z.infer<typeof PurchaseOrderApprovalSchema>
export type PurchaseOrderListItem = z.infer<typeof PurchaseOrderListItemSchema>
export type PurchaseOrder = z.infer<typeof PurchaseOrderSchema>
export type PurchaseOrderList = z.infer<typeof PurchaseOrderListSchema>
export type PurchaseOrderLineInput = z.infer<typeof PurchaseOrderLineInputSchema>
export type PurchaseOrderCreate = z.infer<typeof PurchaseOrderCreateSchema>
export type PurchaseOrderPatch = z.infer<typeof PurchaseOrderPatchSchema>
export type PurchaseOrderAction = z.infer<typeof PurchaseOrderActionSchema>
export type PurchaseOrderReject = z.infer<typeof PurchaseOrderRejectSchema>
export type PurchaseReceiveLine = z.infer<typeof PurchaseReceiveLineSchema>
export type PurchaseReceive = z.infer<typeof PurchaseReceiveSchema>
