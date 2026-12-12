import { z } from 'zod'
import { TelephonyDateTimeSchema, TelephonyRefSchema } from './shared'

export const TelephonyQueueSnapshotStateSchema = z.enum(['ready', 'warming', 'stale', 'unavailable'])
const Seconds = z.number().int().nonnegative()

/** Anonymous members measured by the queue engine. No caller or channel identity crosses this boundary. */
export const TelephonyQueueSnapshotSchema = z.strictObject({
  queue: TelephonyRefSchema,
  state: TelephonyQueueSnapshotStateSchema,
  measuredAt: TelephonyDateTimeSchema.nullable(),
  waitingSeconds: z.array(Seconds).max(1000).nullable(),
  activeCalls: z.array(z.strictObject({
    agent: TelephonyRefSchema.nullable(),
    connectedSeconds: Seconds.nullable(),
  })).max(1000).nullable(),
}).superRefine((row, context) => {
  const measured = row.state === 'ready' || row.state === 'stale'
  if (measured && (!row.measuredAt || row.waitingSeconds === null || row.activeCalls === null)) {
    context.addIssue({ code: 'custom', message: 'a measured snapshot needs its time and members' })
  }
  if (!measured && (row.waitingSeconds !== null || row.activeCalls !== null)) {
    context.addIssue({ code: 'custom', message: 'unknown counts must remain null' })
  }
})

export const TelephonySupervisionSchema = z.strictObject({
  items: z.array(TelephonyQueueSnapshotSchema).max(50),
  total: z.number().int().nonnegative(),
  cellState: z.enum(['ready', 'unknown', 'unavailable']),
})

export type TelephonyQueueSnapshot = z.infer<typeof TelephonyQueueSnapshotSchema>
export type TelephonySupervision = z.infer<typeof TelephonySupervisionSchema>
