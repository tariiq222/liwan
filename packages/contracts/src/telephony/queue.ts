import { z } from 'zod'
import { TelephonyDestinationSchema, TelephonyDestinationWriteSchema } from './destination'
import { TelephonyExtensionNumberSchema, TelephonyExtensionRefSchema } from './extension'
import { TelephonyCollectionSchema, TelephonyIdSchema } from './shared'

export const TelephonyQueueStrategySchema = z.enum(['ring_all', 'longest_idle', 'round_robin', 'sequential', 'random', 'fewest_calls'])
export const TelephonyHoldMusicSchema = z.enum(['default', 'ringback', 'silence'])
// `policy` follows the database's recording settings.
export const TelephonyQueueRecordingSchema = z.enum(['policy', 'never'])

const MemberPositionSchema = z.number().int().min(1)

export const TelephonyQueueMemberSchema = z.strictObject({
  extension: TelephonyExtensionRefSchema,
  position: MemberPositionSchema,
})

export const TelephonyQueueMemberWriteSchema = z.strictObject({
  extensionId: TelephonyIdSchema,
  position: MemberPositionSchema,
})

/**
 * A call queue: callers wait in it until one of its member extensions answers. `number` is the internal number that
 * dials it, unique in the tenant and never an extension's. `maxWaitingCallers` 0 means no limit. A caller nobody
 * answers goes to `noAnswerDestination`.
 */
const QueueObjectSchema = z.strictObject({
  id: TelephonyIdSchema,
  name: z.string().min(1).max(80),
  number: TelephonyExtensionNumberSchema,
  companyId: TelephonyIdSchema,
  active: z.boolean(),
  strategy: TelephonyQueueStrategySchema,
  maxWaitSeconds: z.number().int().min(10).max(7200),
  noAnswerRetries: z.number().int().min(0).max(20),
  maxWaitingCallers: z.number().int().min(0).max(500),
  holdMusic: TelephonyHoldMusicSchema,
  positionAnnouncement: z.boolean(),
  waitTimeAnnouncement: z.boolean(),
  positionAnnouncementSeconds: z.number().int().min(15).max(300),
  recording: TelephonyQueueRecordingSchema,
  callbackEnabled: z.boolean(),
  callbackDelaySeconds: z.number().int().min(15).max(300),
  callbackPromptId: TelephonyIdSchema.nullable(),
  noAnswerDestination: TelephonyDestinationSchema,
  members: z.array(TelephonyQueueMemberSchema),
})

export const TelephonyQueueSchema = QueueObjectSchema.superRefine((queue, context) => {
  if (queue.callbackEnabled && queue.callbackPromptId === null) context.addIssue({ code: 'custom', path: ['callbackPromptId'], message: 'Choose the callback consent recording.' })
  if (queue.callbackEnabled && queue.callbackDelaySeconds >= queue.maxWaitSeconds) context.addIssue({ code: 'custom', path: ['callbackDelaySeconds'], message: 'Offer callback before the maximum wait ends.' })
})

export const TelephonyQueueListSchema = TelephonyCollectionSchema(TelephonyQueueSchema)

/** The body of a queue create or patch. An omitted field keeps its default or stored value. */
export const TelephonyQueueWriteSchema = QueueObjectSchema.omit({ id: true, companyId: true })
  .extend({
    noAnswerDestination: TelephonyDestinationWriteSchema,
    members: z.array(TelephonyQueueMemberWriteSchema),
  })
  .partial()

export const TelephonyQueueDeleteSchema = z.strictObject({
  deleted: z.literal(true),
  id: TelephonyIdSchema,
})

export type TelephonyQueueStrategy = z.infer<typeof TelephonyQueueStrategySchema>
export type TelephonyHoldMusic = z.infer<typeof TelephonyHoldMusicSchema>
export type TelephonyQueueRecording = z.infer<typeof TelephonyQueueRecordingSchema>
export type TelephonyQueueMember = z.infer<typeof TelephonyQueueMemberSchema>
export type TelephonyQueueMemberWrite = z.infer<typeof TelephonyQueueMemberWriteSchema>
export type TelephonyQueue = z.infer<typeof TelephonyQueueSchema>
export type TelephonyQueueList = z.infer<typeof TelephonyQueueListSchema>
export type TelephonyQueueWrite = z.infer<typeof TelephonyQueueWriteSchema>
export type TelephonyQueueDelete = z.infer<typeof TelephonyQueueDeleteSchema>
