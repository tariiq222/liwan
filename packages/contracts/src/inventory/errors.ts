import { z } from 'zod'
import { InventoryStockAccountSchema } from './finance'
import { Ref } from './shared'

// The `details` of the 422 errors the clients act on; the lists are bounded by the server.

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

/**
 * `valuation_in_use`: switching `valuation` or `cost_method` is refused while stock is held or valued moves sit in an open
 * period and the books are not closed. Counts over the whole tenant (no names of branches the caller cannot read);
 * `next_step` names the page that clears it.
 */
export const InventoryValuationInUseDetailsSchema = z.object({
  stock_on_hand: z.number().int().nonnegative(),
  open_period_moves: z.number().int().nonnegative(),
  unclosed_companies: z.number().int().nonnegative(),
  next_step: z.literal('stock_closing'),
}).strict()

/** `stock_accounts_missing`: what the chart of accounts still lacks before a real-time valuation can start. */
export const InventoryStockAccountsMissingDetailsSchema = z.object({
  missing: z.array(InventoryStockAccountSchema).min(1),
}).strict()

export type InventoryNegativeStockDetails = z.infer<typeof InventoryNegativeStockDetailsSchema>
export type InventoryNegativeStockExistsDetails = z.infer<typeof InventoryNegativeStockExistsDetailsSchema>
export type InventoryValuationInUseDetails = z.infer<typeof InventoryValuationInUseDetailsSchema>
export type InventoryStockAccountsMissingDetails = z.infer<typeof InventoryStockAccountsMissingDetailsSchema>
