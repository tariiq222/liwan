import { z } from 'zod'
import { Ref } from './shared'

// The `details` of the two 422 errors the clients act on; both lists are bounded by the server.

/** `negative_stock`: what a refused move would have left below zero. */
export const InventoryNegativeStockDetailsSchema = z.object({
  items: z.array(z.object({
    product: Ref,
    location: Ref,
    quantity_after: z.number().negative(),
  }).strict()),
}).strict()

/** `negative_stock_exists`: the quants of the caller's branches that keep `block` from being turned on (the first 50), and how many more sit where the caller reads nothing. */
export const InventoryNegativeStockExistsDetailsSchema = z.object({
  items: z.array(z.object({
    product: Ref,
    location: Ref,
    quantity: z.number().negative(),
  }).strict()),
  hidden: z.number().int().nonnegative(),
}).strict()

export type InventoryNegativeStockDetails = z.infer<typeof InventoryNegativeStockDetailsSchema>
export type InventoryNegativeStockExistsDetails = z.infer<typeof InventoryNegativeStockExistsDetailsSchema>
