import { z } from 'zod'
import { QueueCountSchema, QueueDateSchema, QueueIdSchema, QueuePointWordSchema } from './shared'

const timezone = z.string().min(1)
const recallLimit = z.number().int().min(1).max(5)
const transferPosition = z.enum(['keep_time', 'end'])
const closingPolicy = z.enum(['serve_remaining', 'cancel_at_close'])
const numberingReset = z.enum(['daily', 'never'])
const displayIdentity = z.enum(['number', 'label'])
const kioskWalkIn = z.enum(['forbidden', 'allowed'])
const announcementLanguage = z.enum(['ar', 'en', 'both'])
const ticketPaper = z.enum(['80mm', '58mm'])
const ticketOutput = z.enum(['print', 'qr', 'both'])
const text = z.string().nullable()

/** GET /queue/settings: the branch's settings, or the defaults at revision 0 before the first save. */
export const QueueSettingsSchema = z.strictObject({
  revision: QueueCountSchema,
  timezone,
  default_point_word: QueuePointWordSchema,
  point_word_custom_ar: text,
  point_word_custom_en: text,
  recall_limit: recallLimit,
  transfer_position: transferPosition,
  closing_policy: closingPolicy,
  numbering_reset: numberingReset,
  /** The day a numbering change applies from. */
  numbering_reset_from: QueueDateSchema.nullable(),
  display_identity: displayIdentity,
  show_estimated_wait: z.boolean(),
  kiosk_walk_in: kioskWalkIn,
  mobile_issuing: z.boolean(),
  announcement_language: announcementLanguage,
  ticket_heading_ar: text,
  ticket_heading_en: text,
  ticket_footer_ar: text,
  ticket_footer_en: text,
  ticket_paper: ticketPaper,
  ticket_output: ticketOutput,
  mobile_entry: z.strictObject({ branch_id: QueueIdSchema, token: z.string().min(1) }).nullable(),
})

/** PATCH /queue/settings: any writable settings plus the required `revision` read from the last GET. */
export const QueueSettingsPatchSchema = z.strictObject({
  revision: QueueCountSchema,
  timezone,
  default_point_word: QueuePointWordSchema,
  point_word_custom_ar: text,
  point_word_custom_en: text,
  recall_limit: recallLimit,
  transfer_position: transferPosition,
  closing_policy: closingPolicy,
  numbering_reset: numberingReset,
  display_identity: displayIdentity,
  show_estimated_wait: z.boolean(),
  kiosk_walk_in: kioskWalkIn,
  mobile_issuing: z.boolean(),
  announcement_language: announcementLanguage,
  ticket_heading_ar: text,
  ticket_heading_en: text,
  ticket_footer_ar: text,
  ticket_footer_en: text,
  ticket_paper: ticketPaper,
  ticket_output: ticketOutput,
}).partial().required({ revision: true })

export type QueueSettings = z.infer<typeof QueueSettingsSchema>
export type QueueSettingsPatch = z.infer<typeof QueueSettingsPatchSchema>
