import { z } from 'zod'
import {
  QueueCountSchema,
  QueueDestinationSchema,
  QueueIdSchema,
  QueueRequestKeySchema,
  QueueTimestampSchema,
} from './shared'
import { QueueSlipSchema, QueueTicketAccessSchema } from './tickets'

const token = z.string().min(1)

export const QueuePublicIssuedSchema = z.strictObject({ access: QueueTicketAccessSchema, slip: QueueSlipSchema })

export const QueueDisplayCallSchema = z.strictObject({
  step_id: QueueIdSchema,
  call_count: QueueCountSchema,
  number: z.string(),
  label: z.string().nullable(),
  queue_public_label: z.string(),
  destination: QueueDestinationSchema,
  called_at: QueueTimestampSchema,
})

export const QueueDisplayBoardSchema = z.strictObject({
  branch_name: z.string(),
  announcement_language: z.enum(['ar', 'en', 'both']),
  /** Today's last calls, newest first. */
  calls: z.array(QueueDisplayCallSchema).max(10),
})

/** `board` is null when the sent cursor is current. */
export const QueueDisplayAnswerSchema = z.strictObject({ cursor: z.string(), board: QueueDisplayBoardSchema.nullable() })

export const QueuePublicServiceSchema = z.strictObject({
  id: QueueIdSchema,
  public_label: z.string(),
  issuing_open: z.boolean(),
  waiting: QueueCountSchema,
  estimated_wait_minutes: QueueCountSchema.nullable(),
})

export const QueueKioskConfigSchema = z.strictObject({
  branch_name: z.string(),
  walk_in: z.boolean(),
  check_in: z.boolean(),
  queues: z.array(QueuePublicServiceSchema),
  priorities: z.array(z.strictObject({ id: QueueIdSchema, name_ar: z.string(), name_en: z.string() })),
})

/** `config` is null when the sent cursor is current. */
export const QueueKioskAnswerSchema = z.strictObject({ cursor: z.string(), config: QueueKioskConfigSchema.nullable() })

export const QueueEntryConfigSchema = z.strictObject({
  branch_name: z.string(),
  queues: z.array(QueuePublicServiceSchema),
})

export const QueuePublicTicketSchema = z.strictObject({
  number: z.string(),
  branch_name: z.string(),
  queue_public_label: z.string(),
  state: z.enum(['waiting', 'called', 'serving', 'closed']),
  label: z.string().nullable(),
  destination: QueueDestinationSchema.nullable(),
  waiting_ahead: QueueCountSchema.nullable(),
  estimated_wait_minutes: QueueCountSchema.nullable(),
  can_cancel: z.boolean(),
})

/** POST /public/queue/kiosks/{id}/tickets. */
export const QueueKioskIssueRequestSchema = z.strictObject({
  token,
  queue_id: QueueIdSchema,
  priority_id: QueueIdSchema.optional(),
  request_key: QueueRequestKeySchema,
})

/** POST /public/queue/entry/tickets. */
export const QueueEntryIssueRequestSchema = z.strictObject({
  branch_id: QueueIdSchema,
  token,
  queue_id: QueueIdSchema,
  request_key: QueueRequestKeySchema,
})

export type QueuePublicIssued = z.infer<typeof QueuePublicIssuedSchema>
export type QueueDisplayCall = z.infer<typeof QueueDisplayCallSchema>
export type QueueDisplayBoard = z.infer<typeof QueueDisplayBoardSchema>
export type QueueDisplayAnswer = z.infer<typeof QueueDisplayAnswerSchema>
export type QueuePublicService = z.infer<typeof QueuePublicServiceSchema>
export type QueueKioskConfig = z.infer<typeof QueueKioskConfigSchema>
export type QueueKioskAnswer = z.infer<typeof QueueKioskAnswerSchema>
export type QueueEntryConfig = z.infer<typeof QueueEntryConfigSchema>
export type QueuePublicTicket = z.infer<typeof QueuePublicTicketSchema>
export type QueueKioskIssueRequest = z.infer<typeof QueueKioskIssueRequestSchema>
export type QueueEntryIssueRequest = z.infer<typeof QueueEntryIssueRequestSchema>
