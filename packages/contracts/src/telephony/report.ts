import { z } from 'zod'
import { TelephonyRefSchema } from './shared'

const Count = z.number().int().nonnegative()
const Seconds = z.number().nonnegative()
export const TelephonyQueueMetricsSchema = z.strictObject({
  total: Count,
  answered: Count,
  abandoned: Count,
  other: Count,
  waitSeconds: Seconds,
  waitCount: Count,
  averageWaitSeconds: Seconds.nullable(),
  talkSeconds: Seconds,
  talkCount: Count,
  averageTalkSeconds: Seconds.nullable(),
  handleSeconds: Seconds,
  averageHandleSeconds: Seconds.nullable(),
  recordingsAvailable: Count.nullable(),
}).refine(value => value.total === value.answered + value.abandoned + value.other, 'Outcomes must sum to total')
  .refine(value => value.waitCount <= value.total && value.talkCount <= value.answered, 'Denominators must fit outcomes')
  .refine(value => value.recordingsAvailable === null || value.recordingsAvailable <= value.total, 'Recordings must fit total')
  .refine(value => value.handleSeconds >= value.talkSeconds, 'Handling time includes talk time')

/** Completed visible queue calls, grouped without caller identities or recording links. Null counts deny recording visibility. */
export const TelephonyQueueReportSchema = z.strictObject({
  from: z.iso.date(),
  to: z.iso.date(),
  timeZone: z.string().min(1),
  summary: TelephonyQueueMetricsSchema,
  byQueue: z.array(TelephonyQueueMetricsSchema.safeExtend({ queue: TelephonyRefSchema })),
  byAgent: z.array(TelephonyQueueMetricsSchema.safeExtend({ agent: TelephonyRefSchema.nullable(), offered: Count, missed: Count })
    .refine(value => value.offered === value.answered + value.missed, 'Offers are answered or missed')),
  byDate: z.array(TelephonyQueueMetricsSchema.safeExtend({ date: z.iso.date() })),
})

export type TelephonyQueueMetrics = z.infer<typeof TelephonyQueueMetricsSchema>
export type TelephonyQueueReport = z.infer<typeof TelephonyQueueReportSchema>
