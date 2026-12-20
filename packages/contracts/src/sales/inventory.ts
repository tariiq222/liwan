import { z } from 'zod'
import { InventoryPickingStateSchema } from '../inventory/pickings'

// The `liwan_inventory_sales` bridge: how a tenant delivers the goods of a confirmed order, the default invoicing policy of
// a new goods product, and the delivery block of the order. Every field here is optional in the Sales shapes that carry it,
// because the bridge adds it only while Inventory is installed and included in the tenant's plan (R8, R10); an absent
// setting means `none` and `ordered`. The delivery itself is Inventory's: it is a picking, validated in Inventory.

/** Whether a confirmed order makes deliveries: `none` (goods are invoiced and nothing moves) or `picking` (a delivery is made on request). */
export const SalesDeliveryModeSchema = z.enum(['none', 'picking'])

/** What a new goods product is invoiced on: the quantity ordered, or the quantity delivered (only with `picking`). */
export const SalesGoodsInvoicePolicySchema = z.enum(['ordered', 'delivered'])

/** The settings of the bridge, read and written with the Sales settings; absent while the tenant has no Inventory. */
export const SalesInventorySettingsShape = {
  delivery_mode: SalesDeliveryModeSchema,
  goods_invoice_policy_default: SalesGoodsInvoicePolicySchema,
} as const

/**
 * Where the goods of the order stand: `none` (every delivery made was cancelled), `to_create` (goods lines without a
 * delivery yet), `waiting` (deliveries made, nothing delivered), `partial` (some delivered, some left) or `delivered`.
 */
export const SalesDeliveryStatusSchema = z.enum(['none', 'to_create', 'waiting', 'partial', 'delivered'])

const Id = z.number().int().positive()

/** One goods line of the order with the quantity ordered and the quantity delivered so far. */
export const SalesOrderDeliveryLineSchema = z.object({
  line_id: Id,
  product: z.object({ id: Id, name: z.string() }).strict(),
  ordered: z.number(),
  delivered: z.number(),
}).strict()

/** A delivery of the order; its page is the Inventory picking. */
export const SalesOrderDeliveryPickingSchema = z.object({
  id: Id,
  name: z.string().min(1),
  state: InventoryPickingStateSchema,
}).strict()

/**
 * The deliveries of a staff order. `pickings` is null for a caller who cannot read Inventory pickings, so no delivery name
 * reaches them. `can_deliver` says the caller may start the delivery now. The whole block is null for a quotation
 * (the goods are not due yet), and while the effective mode is `none` and the order has no delivery move.
 */
export const SalesOrderDeliverySchema = z.object({
  status: SalesDeliveryStatusSchema,
  lines: z.array(SalesOrderDeliveryLineSchema),
  pickings: z.array(SalesOrderDeliveryPickingSchema).nullable(),
  can_deliver: z.boolean(),
}).strict()

/** The 422, 403 and 409 codes of the bridge routes and of the settings and product writes it extends. */
export const SalesDeliveryErrorCodeSchema = z.enum([
  'open_deliveries', 'delivered_products_exist', 'delivery_off', 'policy_in_use', 'order_not_confirmed', 'order_locked', 'nothing_to_deliver',
])

/** `open_deliveries`: the open delivery moves that keep the mode from going back to `none` (the first 50, each with its transfer and product, and how many more sit where the caller reads nothing). */
export const SalesOpenDeliveriesDetailsSchema = z.object({
  items: z.array(z.object({
    picking: z.object({ id: Id, name: z.string() }).strict(),
    product: z.object({ id: Id, name: z.string() }).strict(),
  }).strict()),
  hidden: z.number().int().nonnegative(),
}).strict()

/** `delivered_products_exist`: how many goods products are still invoiced on delivery. */
export const SalesDeliveredProductsDetailsSchema = z.object({ count: z.number().int().positive() }).strict()

export type SalesDeliveryMode = z.infer<typeof SalesDeliveryModeSchema>
export type SalesGoodsInvoicePolicy = z.infer<typeof SalesGoodsInvoicePolicySchema>
export type SalesDeliveryStatus = z.infer<typeof SalesDeliveryStatusSchema>
export type SalesOrderDeliveryLine = z.infer<typeof SalesOrderDeliveryLineSchema>
export type SalesOrderDeliveryPicking = z.infer<typeof SalesOrderDeliveryPickingSchema>
export type SalesOrderDelivery = z.infer<typeof SalesOrderDeliverySchema>
export type SalesDeliveryErrorCode = z.infer<typeof SalesDeliveryErrorCodeSchema>
export type SalesOpenDeliveriesDetails = z.infer<typeof SalesOpenDeliveriesDetailsSchema>
export type SalesDeliveredProductsDetails = z.infer<typeof SalesDeliveredProductsDetailsSchema>
