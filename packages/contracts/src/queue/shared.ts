import { z } from 'zod'

export const QueueTimestampSchema = z.string().regex(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/)
export const QueueDateSchema = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)
export const QueueIdSchema = z.number().int().positive()
export const QueueCountSchema = z.number().int().nonnegative()

export const QueuePointWordSchema = z.enum(['window', 'clinic', 'room', 'desk', 'counter', 'custom'])
export const QueueCallOrderSchema = z.enum(['promised_time', 'arrival', 'booked_first', 'ratio', 'separate'])

/** Made by the client, one per issuing attempt; the server never returns it. */
export const QueueRequestKeySchema = z.string().regex(/^[A-Za-z0-9_-]{16,64}$/)

/** `id` is a res.users id. */
export const QueueUserRefSchema = z.strictObject({ id: QueueIdSchema, name: z.string() })

export const QueueServiceRefSchema = z.strictObject({
  id: QueueIdSchema,
  name_ar: z.string(),
  name_en: z.string(),
  public_label: z.string(),
  prefix: z.string(),
})

/** Where a called ticket goes: the point word and label, or a consumer's label in both. */
export const QueueDestinationSchema = z.strictObject({ ar: z.string(), en: z.string() })

export type QueuePointWord = z.infer<typeof QueuePointWordSchema>
export type QueueCallOrder = z.infer<typeof QueueCallOrderSchema>
export type QueueRequestKey = z.infer<typeof QueueRequestKeySchema>
export type QueueUserRef = z.infer<typeof QueueUserRefSchema>
export type QueueServiceRef = z.infer<typeof QueueServiceRefSchema>
export type QueueDestination = z.infer<typeof QueueDestinationSchema>
