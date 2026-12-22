import { z } from 'zod'

export const SubscriptionsRecordSchema = z.object({
  id: z.number().int().positive(),
  name: z.string(),
}).strict()

export const SubscriptionsRecordListSchema = z.object({
  items: z.array(SubscriptionsRecordSchema),
  total: z.number().int().nonnegative(),
}).strict()

export type SubscriptionsRecord = z.infer<typeof SubscriptionsRecordSchema>
export type SubscriptionsRecordList = z.infer<typeof SubscriptionsRecordListSchema>
