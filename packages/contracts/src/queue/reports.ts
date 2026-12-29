import { z } from 'zod'
import { QueueCountSchema, QueueDateSchema, QueueIdSchema } from './shared'

const seconds = z.number().nonnegative().nullable()

export const QueueReportRowSchema = z.strictObject({
  id: QueueIdSchema,
  name_ar: z.string(),
  /** Null outside `by_queue`: a point and an agent have one name, in `name_ar`. */
  name_en: z.string().nullable(),
  /** Null outside `by_queue`. */
  issued: QueueCountSchema.nullable(),
  called: QueueCountSchema,
  served: QueueCountSchema,
  no_show: QueueCountSchema,
  cancelled: QueueCountSchema,
  transferred: QueueCountSchema,
  avg_wait_seconds: seconds,
  avg_service_seconds: seconds,
})

export const QueueReportSchema = z.strictObject({
  from: QueueDateSchema,
  to: QueueDateSchema,
  by_queue: z.array(QueueReportRowSchema),
  by_point: z.array(QueueReportRowSchema),
  by_agent: z.array(QueueReportRowSchema),
})

export type QueueReportRow = z.infer<typeof QueueReportRowSchema>
export type QueueReport = z.infer<typeof QueueReportSchema>
