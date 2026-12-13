import { z } from 'zod'
import { TelephonyExtensionRefSchema } from './extension'
import { TelephonyIdSchema } from './shared'

export const TelephonyPersonalDestinationSchema = z.strictObject({
  type: z.enum(['extension', 'queue']),
  id: TelephonyIdSchema,
})

export const TelephonyMyRoutingWriteSchema = z.strictObject({
  doNotDisturb: z.boolean(),
  ringSeconds: z.number().int().min(5).max(60),
  dndDestination: TelephonyPersonalDestinationSchema.nullable(),
  noAnswerDestination: TelephonyPersonalDestinationSchema.nullable(),
})

export const TelephonyMyRoutingSchema = TelephonyMyRoutingWriteSchema.extend({
  extension: TelephonyExtensionRefSchema,
  pending: z.boolean(),
  extensions: z.array(TelephonyExtensionRefSchema),
  queues: z.array(z.strictObject({ id: TelephonyIdSchema, number: z.string().regex(/^\d{2,10}$/), name: z.string().min(1) })),
})

export type TelephonyPersonalDestination = z.infer<typeof TelephonyPersonalDestinationSchema>
export type TelephonyMyRoutingWrite = z.infer<typeof TelephonyMyRoutingWriteSchema>
export type TelephonyMyRouting = z.infer<typeof TelephonyMyRoutingSchema>
