import { z } from 'zod'
import { Id, listOf, Ref } from './shared'

// Warehouses are read-only here: the application creates, renames and archives none.

export const InventoryWarehouseSchema = z.object({
  id: Id,
  name: z.string().min(1),
  code: z.string().min(1),
  company: Ref,
  // The warehouse's own stock location, the root of its internal locations.
  stock_location: Ref,
}).strict()

export const InventoryWarehouseListSchema = listOf(InventoryWarehouseSchema)

export type InventoryWarehouse = z.infer<typeof InventoryWarehouseSchema>
export type InventoryWarehouseList = z.infer<typeof InventoryWarehouseListSchema>
