import { z } from 'zod'
import { listOf, Ref } from './shared'

// Stock on hand. Quantities only: the application carries no cost or valuation.

const Quantities = {
  quantity: z.number(),
  reserved: z.number(),
  available: z.number(),
  // True when the quantity is below zero.
  negative: z.boolean(),
}

/** What one product holds in one internal location (`GET /inventory/stock`). */
export const InventoryStockRowSchema = z.object({
  product: Ref,
  location: Ref,
  warehouse: Ref.nullable(),
  unit: z.string().nullable(),
  ...Quantities,
}).strict()

export const InventoryStockListSchema = listOf(InventoryStockRowSchema)

export const InventoryStockLocationSchema = z.object({
  location: Ref,
  ...Quantities,
}).strict()

/** One product's totals and the locations that hold it (`GET /inventory/stock/products/{id}`). */
export const InventoryProductStockSchema = z.object({
  product: Ref,
  unit: z.string().nullable(),
  ...Quantities,
  locations: z.array(InventoryStockLocationSchema),
}).strict()

export type InventoryStockRow = z.infer<typeof InventoryStockRowSchema>
export type InventoryStockList = z.infer<typeof InventoryStockListSchema>
export type InventoryStockLocation = z.infer<typeof InventoryStockLocationSchema>
export type InventoryProductStock = z.infer<typeof InventoryProductStockSchema>
