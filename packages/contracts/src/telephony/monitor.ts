import { z } from 'zod'
import { TelephonyExtensionRefSchema } from './extension'

/** The answer to a request to listen to a live call: the extension the phone system will ring to carry the audio. */
export const TelephonyMonitorRequestSchema = z.strictObject({
  requested: z.literal(true),
  extension: TelephonyExtensionRefSchema,
})

/** What an agent learns about being listened to, and nothing about who listens. */
export const TelephonyMonitorNoticeSchema = z.strictObject({
  monitored: z.boolean(),
})

export type TelephonyMonitorRequest = z.infer<typeof TelephonyMonitorRequestSchema>
export type TelephonyMonitorNotice = z.infer<typeof TelephonyMonitorNoticeSchema>
