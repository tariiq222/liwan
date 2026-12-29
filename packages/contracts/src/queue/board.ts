import { z } from 'zod'
import {
  QueueCallOrderSchema,
  QueueCountSchema,
  QueueDateSchema,
  QueueIdSchema,
  QueueServiceRefSchema,
  QueueTimestampSchema,
  QueueUserRefSchema,
} from './shared'
import { QueueTicketSchema } from './tickets'

export const QueueBoardSchema = z.strictObject({
  day: QueueDateSchema,
  server_time: QueueTimestampSchema,
  cursor: z.string(),
  my_point_id: QueueIdSchema.nullable(),
  queues: z.array(z.strictObject({
    queue: QueueServiceRefSchema,
    call_order: QueueCallOrderSchema,
    issuing_open: z.boolean(),
    waiting: QueueCountSchema,
    longest_wait_seconds: QueueCountSchema.nullable(),
    /** In call order. */
    next: z.array(QueueTicketSchema).max(5),
  })),
  points: z.array(z.strictObject({
    id: QueueIdSchema,
    label: z.string(),
    queue_ids: z.array(QueueIdSchema),
    operator: QueueUserRefSchema.nullable(),
    opened_at: QueueTimestampSchema.nullable(),
    current: QueueTicketSchema.nullable(),
  })),
})

/** The payload of the `liwan/queue` bus channel. */
export const QueueBusEventSchema = z.strictObject({ company_id: QueueIdSchema, queue_ids: z.array(QueueIdSchema) })

export type QueueBoard = z.infer<typeof QueueBoardSchema>
export type QueueBusEvent = z.infer<typeof QueueBusEventSchema>
