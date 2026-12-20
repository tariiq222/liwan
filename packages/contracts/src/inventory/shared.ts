import { z } from 'zod'

// Building blocks shared by the inventory contracts. Not part of the barrel: only the sibling files import them.

export const Id = z.number().int().positive()
export const Ref = z.object({ id: Id, name: z.string() }).strict()

/** Wrap an item schema in the `{items, total}` list envelope. */
export function listOf<T extends z.ZodType>(item: T) {
  return z.object({ items: z.array(item), total: z.number().int().nonnegative() }).strict()
}

export const INVENTORY_LIMITS = {
  name: 200, note: 2000, reason: 500, adjustmentLines: 100, pickingLines: 100, quantity: 1_000_000,
} as const

/** A quantity to move, scrap or demand: above zero and bounded. */
export const PositiveQuantity = z.number().positive().max(INVENTORY_LIMITS.quantity)
