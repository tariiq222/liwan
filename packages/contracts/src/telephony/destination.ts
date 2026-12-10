import { z } from 'zod'
import { TelephonyExtensionRefSchema } from './extension'
import { TelephonyIdSchema, TelephonyNumberSchema, TelephonyRefSchema } from './shared'

/** Where a call is sent: a DID routes to one, and a queue sends an unanswered caller to one. */
export const TelephonyDestinationTypeSchema = z.enum(['extension', 'queue', 'announcement', 'external', 'hangup'])
export const TelephonyAnnouncementSchema = z.enum(['unavailable', 'try_later', 'closed'])

type DestinationType = z.infer<typeof TelephonyDestinationTypeSchema>

/** `type` names the one target member that is set; `hangup` has none. */
const matchesType = <K extends string>(members: Record<DestinationType, K | null>) =>
  (value: { type: DestinationType } & Partial<Record<K, unknown>>) =>
    Object.values<K | null>(members).every(key => key === null || (value[key] != null) === (members[value.type] === key))

export const TelephonyDestinationSchema = z
  .strictObject({
    type: TelephonyDestinationTypeSchema,
    extension: TelephonyExtensionRefSchema.nullable(),
    queue: TelephonyRefSchema.nullable(),
    announcement: TelephonyAnnouncementSchema.nullable(),
    number: TelephonyNumberSchema.nullable(),
  })
  .refine(
    matchesType({ extension: 'extension', queue: 'queue', announcement: 'announcement', external: 'number', hangup: null }),
    'exactly the member matching type is set',
  )

/** The write form of a destination: the target travels as an id, an announcement key or an E.164 number. */
export const TelephonyDestinationWriteSchema = z
  .strictObject({
    type: TelephonyDestinationTypeSchema,
    extensionId: TelephonyIdSchema.optional(),
    queueId: TelephonyIdSchema.optional(),
    announcement: TelephonyAnnouncementSchema.optional(),
    number: TelephonyNumberSchema.optional(),
  })
  .refine(
    matchesType({ extension: 'extensionId', queue: 'queueId', announcement: 'announcement', external: 'number', hangup: null }),
    'exactly the member matching type is set',
  )

export type TelephonyDestinationType = z.infer<typeof TelephonyDestinationTypeSchema>
export type TelephonyAnnouncement = z.infer<typeof TelephonyAnnouncementSchema>
export type TelephonyDestination = z.infer<typeof TelephonyDestinationSchema>
export type TelephonyDestinationWrite = z.infer<typeof TelephonyDestinationWriteSchema>
