import { z } from 'zod'
import { TelephonyExtensionRefSchema } from './extension'
import { TelephonyCollectionSchema, TelephonyDateTimeSchema, TelephonyIdSchema, TelephonyRefSchema } from './shared'

export const TelephonyAgentStatusSchema = z.enum(['available', 'break', 'offline'])

/** A reason a tenant offers an agent who goes on break. */
export const TelephonyBreakReasonSchema = z.strictObject({
  id: TelephonyIdSchema,
  name: z.string().min(1).max(60),
  active: z.boolean(),
  sequence: z.number().int(),
})

export const TelephonyBreakReasonListSchema = TelephonyCollectionSchema(TelephonyBreakReasonSchema)

export const TelephonyBreakReasonDeleteSchema = z.strictObject({
  deleted: z.literal(true),
  id: TelephonyIdSchema,
})

/**
 * An extension as a queue agent. `autoReason` says why the system, not a person, set the status. `deviceRegistered`
 * is null when the phone system cannot be reached.
 */
export const TelephonyAgentSchema = z.strictObject({
  extension: TelephonyExtensionRefSchema,
  user: TelephonyRefSchema.nullable(),
  status: TelephonyAgentStatusSchema,
  breakReason: TelephonyRefSchema.nullable(),
  statusChangedAt: TelephonyDateTimeSchema,
  autoReason: z.literal('missed_calls').nullable(),
  deviceRegistered: z.boolean().nullable(),
  queues: z.array(TelephonyRefSchema),
})

export const TelephonyAgentListSchema = TelephonyCollectionSchema(TelephonyAgentSchema)

export const TelephonyAgentStatusWriteSchema = z
  .strictObject({
    status: TelephonyAgentStatusSchema,
    breakReasonId: TelephonyIdSchema.optional(),
  })
  .refine(
    ({ status, breakReasonId }) => status === 'break' || breakReasonId === undefined,
    { message: 'a break reason only goes with a break', path: ['breakReasonId'] },
  )

export type TelephonyAgentStatus = z.infer<typeof TelephonyAgentStatusSchema>
export type TelephonyBreakReason = z.infer<typeof TelephonyBreakReasonSchema>
export type TelephonyBreakReasonList = z.infer<typeof TelephonyBreakReasonListSchema>
export type TelephonyBreakReasonDelete = z.infer<typeof TelephonyBreakReasonDeleteSchema>
export type TelephonyAgent = z.infer<typeof TelephonyAgentSchema>
export type TelephonyAgentList = z.infer<typeof TelephonyAgentListSchema>
export type TelephonyAgentStatusWrite = z.infer<typeof TelephonyAgentStatusWriteSchema>
