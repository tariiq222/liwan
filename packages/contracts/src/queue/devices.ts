import { z } from 'zod'
import { QueueCountSchema, QueueIdSchema, QueueTimestampSchema } from './shared'

const kind = z.enum(['display', 'kiosk'])
const name = z.string().trim().min(1)

export const QueueDeviceSchema = z.strictObject({
  id: QueueIdSchema,
  name: z.string(),
  kind,
  queue_ids: z.array(QueueIdSchema),
  paired_at: QueueTimestampSchema,
  last_seen_at: QueueTimestampSchema.nullable(),
  voice_available: z.boolean().nullable(),
})

export const QueueDeviceListSchema = z.strictObject({ items: z.array(QueueDeviceSchema), total: QueueCountSchema })

/** POST /queue/devices/pair: the server accepts the code in lowercase or with spaces. */
export const QueueDevicePairRequestSchema = z.strictObject({
  code: z.string().min(1),
  kind,
  name,
  queue_ids: z.array(QueueIdSchema),
})

export const QueueDevicePatchSchema = z.strictObject({
  name: name.optional(),
  queue_ids: z.array(QueueIdSchema).optional(),
})

export const QueuePairingSchema = z.strictObject({
  device_id: QueueIdSchema,
  code: z.string().min(1),
  secret: z.string().min(1),
  expires_at: QueueTimestampSchema,
})

export const QueuePairingStatusSchema = z.strictObject({
  state: z.enum(['pending', 'paired']),
  kind: kind.nullable(),
  /** Answered once. */
  token: z.string().min(1).nullable(),
})

export type QueueDevice = z.infer<typeof QueueDeviceSchema>
export type QueueDeviceList = z.infer<typeof QueueDeviceListSchema>
export type QueueDevicePairRequest = z.infer<typeof QueueDevicePairRequestSchema>
export type QueueDevicePatch = z.infer<typeof QueueDevicePatchSchema>
export type QueuePairing = z.infer<typeof QueuePairingSchema>
export type QueuePairingStatus = z.infer<typeof QueuePairingStatusSchema>
