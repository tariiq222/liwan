import { z } from 'zod'
import { Id, INVENTORY_LIMITS, listOf, PositiveQuantity, Ref } from './shared'

export const InventoryScrapSchema = z.object({
  id: Id,
  name: z.string().min(1),
  date: z.string(),
  product: Ref,
  location: Ref,
  quantity: z.number().positive(),
  unit: z.string().nullable(),
  reason: z.string().nullable(),
}).strict()

export const InventoryScrapListSchema = listOf(InventoryScrapSchema)

/** `POST /inventory/scraps`: the scrap is done as it is created. */
export const InventoryScrapCreateSchema = z.object({
  product_id: Id,
  location_id: Id,
  quantity: PositiveQuantity,
  reason: z.string().trim().min(1).max(INVENTORY_LIMITS.reason).nullable().optional(),
}).strict()

export type InventoryScrap = z.infer<typeof InventoryScrapSchema>
export type InventoryScrapList = z.infer<typeof InventoryScrapListSchema>
export type InventoryScrapCreate = z.infer<typeof InventoryScrapCreateSchema>
