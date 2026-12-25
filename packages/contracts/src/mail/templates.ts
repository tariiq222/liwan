import { z } from 'zod'

const WHATSAPP_TEMPLATE_SID_RE = /^HX[0-9a-fA-F]{32}$/

const MessageTemplateTextShape = {
  subject_ar: z.string(),
  subject_en: z.string(),
  body_ar: z.string(),
  body_en: z.string(),
  sms_ar: z.string(),
  sms_en: z.string(),
}

const MessageTemplateDraftShape = {
  subject_ar: z.string().max(200).optional(),
  subject_en: z.string().max(200).optional(),
  body_ar: z.string().max(4000).optional(),
  body_en: z.string().max(4000).optional(),
  sms_ar: z.string().max(1000).optional(),
  sms_en: z.string().max(1000).optional(),
}

export const MessageTemplateChannelSchema = z.enum(['email', 'sms', 'whatsapp'])
export const MessageTemplateLangSchema = z.enum(['ar', 'en'])
export const SmsEncodingSchema = z.enum(['gsm7', 'ucs2'])

/** Character and segment budget of one SMS template body. */
export const SmsMetricsSchema = z.object({
  encoding: SmsEncodingSchema,
  chars: z.number().int().nonnegative(),
  segments: z.number().int().nonnegative(),
  per_segment: z.number().int().positive(),
}).strict()

/** One placeholder variable a message template exposes to authors and preview rendering. */
export const MessageTemplateVariableSchema = z.object({
  key: z.string().regex(/^[a-z][a-z0-9_]*$/),
  label_ar: z.string().min(1),
  label_en: z.string().min(1),
  sample_ar: z.string(),
  sample_en: z.string(),
}).strict()

/** Editable text and WhatsApp SID values of a message template (current or default). */
export const MessageTemplateValuesSchema = z.object({
  ...MessageTemplateTextShape,
  whatsapp_template_sid: z.string().regex(WHATSAPP_TEMPLATE_SID_RE).nullable(),
}).strict()

/** Rendered template text with sample variable values substituted. */
export const MessageTemplatePreviewSchema = z.object(MessageTemplateTextShape).strict()

/** One registered message template with its current values, defaults, preview and SMS metrics. */
export const MessageTemplateSchema = z.object({
  key: z.string().regex(/^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$/),
  app: z.string().min(1),
  owner: z.string().min(1),
  channels: z.array(MessageTemplateChannelSchema).min(1),
  auto_channels: z.array(MessageTemplateChannelSchema),
  title_ar: z.string().min(1),
  title_en: z.string().min(1),
  description_ar: z.string().min(1),
  description_en: z.string().min(1),
  is_customized: z.boolean(),
  revision: z.number().int().nonnegative(),
  updated_at: z.string().min(1).nullable(),
  variables: z.array(MessageTemplateVariableSchema),
  values: MessageTemplateValuesSchema,
  defaults: MessageTemplateValuesSchema,
  preview: MessageTemplatePreviewSchema,
  sms_metrics: z.object({
    ar: SmsMetricsSchema,
    en: SmsMetricsSchema,
  }).strict(),
}).strict()

export const MessageTemplateListSchema = z.object({
  items: z.array(MessageTemplateSchema),
  total: z.number().int().nonnegative(),
}).strict()

/** PATCH body updating one tenant message template override against an expected revision. */
export const MessageTemplatePatchSchema = z.object({
  revision: z.number().int().nonnegative(),
  ...MessageTemplateDraftShape,
  whatsapp_template_sid: z.string().regex(WHATSAPP_TEMPLATE_SID_RE).nullable().optional(),
}).strict()

/** POST /reset body restoring a template to its registered defaults. */
export const MessageTemplateResetSchema = z.object({
  revision: z.number().int().nonnegative(),
}).strict()

/** Optional unsaved draft overrides used when sending a test message. */
export const MessageTemplateDraftSchema = z.object(MessageTemplateDraftShape).strict()

export const MessageTemplateTestEmailSchema = z.object({
  channel: z.literal('email'),
  lang: MessageTemplateLangSchema.optional(),
  draft: MessageTemplateDraftSchema.optional(),
}).strict()

export const MessageTemplateTestSmsSchema = z.object({
  channel: z.literal('sms'),
  lang: MessageTemplateLangSchema.optional(),
  to: z.string().trim().min(1).max(32),
  sender_id: z.number().int().positive().optional(),
  draft: MessageTemplateDraftSchema.optional(),
}).strict()

/** POST /test body sending a sample email or SMS for one template. */
export const MessageTemplateTestSchema = z.discriminatedUnion('channel', [
  MessageTemplateTestEmailSchema,
  MessageTemplateTestSmsSchema,
])

/** Result of POST /test for either email or SMS delivery. */
export const MessageTemplateTestResultSchema = z.discriminatedUnion('channel', [
  z.object({
    channel: z.literal('email'),
    mail_id: z.number().int().positive(),
    state: z.string().min(1),
  }).strict(),
  z.object({
    channel: z.literal('sms'),
    message_id: z.number().int().positive(),
    state: z.string().min(1),
    segments: z.number().int().nonnegative(),
  }).strict(),
])

export type MessageTemplateChannel = z.infer<typeof MessageTemplateChannelSchema>
export type MessageTemplateLang = z.infer<typeof MessageTemplateLangSchema>
export type SmsEncoding = z.infer<typeof SmsEncodingSchema>
export type SmsMetrics = z.infer<typeof SmsMetricsSchema>
export type MessageTemplateVariable = z.infer<typeof MessageTemplateVariableSchema>
export type MessageTemplateValues = z.infer<typeof MessageTemplateValuesSchema>
export type MessageTemplatePreview = z.infer<typeof MessageTemplatePreviewSchema>
export type MessageTemplate = z.infer<typeof MessageTemplateSchema>
export type MessageTemplateList = z.infer<typeof MessageTemplateListSchema>
export type MessageTemplatePatch = z.infer<typeof MessageTemplatePatchSchema>
export type MessageTemplateReset = z.infer<typeof MessageTemplateResetSchema>
export type MessageTemplateDraft = z.infer<typeof MessageTemplateDraftSchema>
export type MessageTemplateTestEmail = z.infer<typeof MessageTemplateTestEmailSchema>
export type MessageTemplateTestSms = z.infer<typeof MessageTemplateTestSmsSchema>
export type MessageTemplateTest = z.infer<typeof MessageTemplateTestSchema>
export type MessageTemplateTestResult = z.infer<typeof MessageTemplateTestResultSchema>
