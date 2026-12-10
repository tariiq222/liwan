import { z } from 'zod'
import { TelephonyAnnouncementSchema, TelephonyDestinationTypeSchema } from './destination'
import { TelephonyHoldMusicSchema, TelephonyQueueRecordingSchema, TelephonyQueueStrategySchema } from './queue'

export const TelephonyAgentStatusPolicySchema = z.enum(['agent', 'supervisor', 'both'])

/**
 * The database's telephony settings, field for field with the liwan_telephony settings serializer. The recording keys
 * say whether calls are recorded, whether the party that answers hears the notice once it answers, and how many days
 * the agent keeps a recording before the retention cron deletes it. The queue and agent keys are the defaults of a new
 * queue, the timing every queue shares, who may change an agent's status, and when a missed or abandoned call counts.
 * One policy per Odoo database, because one phone system serves it: a `telephony.use` holder of any company reads it,
 * and only a `telephony.manage` holder of the root company writes it. The bounds are the model's declared ranges.
 */
export const TelephonySettingsSchema = z.strictObject({
  recordingPolicy: z.enum(['always', 'off']),
  recordingAnnouncement: z.boolean(),
  recordingRetentionDays: z.number().int().min(1).max(3650),
  queueDefaultStrategy: TelephonyQueueStrategySchema,
  queueRingSeconds: z.number().int().min(5).max(120),
  queueWrapUpSeconds: z.number().int().min(0).max(600),
  queueDefaultMaxWaitingCallers: z.number().int().min(0).max(500),
  queueDefaultHoldMusic: TelephonyHoldMusicSchema,
  abandonedThresholdSeconds: z.number().int().min(0).max(120),
  agentStatusPolicy: TelephonyAgentStatusPolicySchema,
  // 0 turns the automatic break off.
  agentAutoUnavailableMissedCalls: z.number().int().min(0).max(20),
})

/** The choices, defaults and numeric bounds the settings and queue forms are built from. */
export const TelephonySettingsOptionsSchema = z.strictObject({
  enums: z.strictObject({
    strategy: z.array(TelephonyQueueStrategySchema),
    holdMusic: z.array(TelephonyHoldMusicSchema),
    agentStatusPolicy: z.array(TelephonyAgentStatusPolicySchema),
    recording: z.array(TelephonyQueueRecordingSchema),
    destinationType: z.array(TelephonyDestinationTypeSchema),
    announcement: z.array(TelephonyAnnouncementSchema),
  }),
  defaults: z.record(z.string(), z.union([z.string(), z.number(), z.boolean()])),
  ranges: z.record(z.string(), z.tuple([z.number().int(), z.number().int()])),
})

export type TelephonyAgentStatusPolicy = z.infer<typeof TelephonyAgentStatusPolicySchema>
export type TelephonySettings = z.infer<typeof TelephonySettingsSchema>
export type TelephonySettingsOptions = z.infer<typeof TelephonySettingsOptionsSchema>
