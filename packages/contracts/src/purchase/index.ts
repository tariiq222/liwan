import { z } from 'zod'

export const PurchaseRecordSchema = z.object({
  id: z.number().int().positive(),
  name: z.string(),
}).strict()

export const PurchaseRecordListSchema = z.object({
  items: z.array(PurchaseRecordSchema),
  total: z.number().int().nonnegative(),
}).strict()

export type PurchaseRecord = z.infer<typeof PurchaseRecordSchema>
export type PurchaseRecordList = z.infer<typeof PurchaseRecordListSchema>
