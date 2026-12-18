import { z } from 'zod'

export const InventoryRecordSchema = z.object({
  id: z.number().int().positive(),
  name: z.string(),
}).strict()

export const InventoryRecordListSchema = z.object({
  items: z.array(InventoryRecordSchema),
  total: z.number().int().nonnegative(),
}).strict()

export type InventoryRecord = z.infer<typeof InventoryRecordSchema>
export type InventoryRecordList = z.infer<typeof InventoryRecordListSchema>
