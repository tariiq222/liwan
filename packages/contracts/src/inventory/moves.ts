import { z } from 'zod'
import { Id, listOf, Ref } from './shared'

/** Why stock moved: a receipt in, a delivery out, a transfer between internal locations, a count correction, or scrap. */
export const InventoryMoveKindSchema = z.enum(['receipt', 'delivery', 'internal', 'adjustment', 'scrap'])

export const InventoryMoveStateSchema = z.enum(['draft', 'waiting', 'confirmed', 'partially_available', 'assigned', 'done', 'cancelled'])

/** One line of the move ledger (`GET /inventory/moves`). */
export const InventoryMoveSchema = z.object({
  id: Id,
  kind: InventoryMoveKindSchema,
  state: InventoryMoveStateSchema,
  date: z.string(),
  reference: z.string().nullable(),
  picking: Ref.nullable(),
  product: Ref,
  source: Ref,
  destination: Ref,
  quantity: z.number(),
  unit: z.string().nullable(),
}).strict()

export const InventoryMoveListSchema = listOf(InventoryMoveSchema)

export type InventoryMoveKind = z.infer<typeof InventoryMoveKindSchema>
export type InventoryMoveState = z.infer<typeof InventoryMoveStateSchema>
export type InventoryMove = z.infer<typeof InventoryMoveSchema>
export type InventoryMoveList = z.infer<typeof InventoryMoveListSchema>
