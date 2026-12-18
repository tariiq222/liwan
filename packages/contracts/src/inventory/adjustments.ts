import { z } from 'zod'
import { Id, INVENTORY_LIMITS, listOf, Ref } from './shared'

// A stock count: the counted quantity of each storable product in one location replaces what the system held.

/** One line applied by a count (`GET /inventory/adjustments`); `difference` is `counted - previous`. */
export const InventoryAdjustmentSchema = z.object({
  id: Id,
  date: z.string(),
  reference: z.string().nullable(),
  product: Ref,
  location: Ref,
  unit: z.string().nullable(),
  previous: z.number(),
  counted: z.number().min(0),
  difference: z.number(),
}).strict()

export const InventoryAdjustmentListSchema = listOf(InventoryAdjustmentSchema)

export const InventoryAdjustmentLineInputSchema = z.object({
  product_id: Id,
  count: z.number().min(0).max(INVENTORY_LIMITS.quantity),
}).strict()

/** `POST /inventory/adjustments`: answered with the applied lines as an `InventoryAdjustmentList`. */
export const InventoryAdjustmentCreateSchema = z.object({
  location_id: Id,
  note: z.string().max(INVENTORY_LIMITS.note).nullable().optional(),
  lines: z.array(InventoryAdjustmentLineInputSchema).min(1).max(INVENTORY_LIMITS.adjustmentLines),
}).strict()

export type InventoryAdjustment = z.infer<typeof InventoryAdjustmentSchema>
export type InventoryAdjustmentList = z.infer<typeof InventoryAdjustmentListSchema>
export type InventoryAdjustmentLineInput = z.infer<typeof InventoryAdjustmentLineInputSchema>
export type InventoryAdjustmentCreate = z.infer<typeof InventoryAdjustmentCreateSchema>
