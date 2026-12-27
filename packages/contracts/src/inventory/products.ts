import { z } from 'zod'
import { listOf, Ref } from './shared'

/** An active storable product.product variant, never a product.template id; no price or valuation. */
export const InventoryProductPickSchema = Ref
export const InventoryProductPickListSchema = listOf(InventoryProductPickSchema)
export type InventoryProductPick = z.infer<typeof InventoryProductPickSchema>
