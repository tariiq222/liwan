import { z } from 'zod'
import {
  QueueCountSchema,
  QueueDateSchema,
  QueueDestinationSchema,
  QueueIdSchema,
  QueueRequestKeySchema,
  QueueServiceRefSchema,
  QueueTimestampSchema,
  QueueUserRefSchema,
} from './shared'

export const QueueStepSchema = z.strictObject({
  id: QueueIdSchema,
  queue: QueueServiceRefSchema,
  state: z.enum(['waiting', 'called', 'serving', 'left']),
  outcome: z.enum(['served', 'no_show', 'cancelled', 'transferred']).nullable(),
  entered_at: QueueTimestampSchema,
  queued_at: QueueTimestampSchema,
  sent_back: z.boolean(),
  called_at: QueueTimestampSchema.nullable(),
  call_count: QueueCountSchema,
  called_by: QueueUserRefSchema.nullable(),
  point: z.strictObject({ id: QueueIdSchema, label: z.string() }).nullable(),
  destination: QueueDestinationSchema.nullable(),
  started_at: QueueTimestampSchema.nullable(),
  left_at: QueueTimestampSchema.nullable(),
  auto_closed: z.boolean(),
  service_owned: z.boolean(),
})

/** What the caller may do with the ticket now. */
export const QueueTicketActionSchema = z.enum(['recall', 'postpone', 'start', 'finish', 'no_show', 'transfer', 'cancel'])

export const QueueTicketSchema = z.strictObject({
  id: QueueIdSchema,
  number: z.string(),
  day: QueueDateSchema,
  state: z.enum(['open', 'closed']),
  priority_class: z.enum(['booked', 'walk_in', 'special']),
  priority: z.strictObject({ id: QueueIdSchema, name_ar: z.string(), name_en: z.string() }).nullable(),
  display_label: z.string().nullable(),
  source: z.enum(['reception', 'kiosk', 'mobile', 'consumer']),
  /** Loose: a bridge adds its own keys beside `kind`. */
  links: z.array(z.looseObject({ kind: z.string() })),
  promised_at: QueueTimestampSchema.nullable(),
  created_at: QueueTimestampSchema,
  /** Oldest first; the last is the current step. */
  steps: z.array(QueueStepSchema),
  actions: z.array(QueueTicketActionSchema),
})

export const QueueTicketListSchema = z.strictObject({ items: z.array(QueueTicketSchema), total: QueueCountSchema })

export const QueueSlipSchema = z.strictObject({
  number: z.string(),
  branch_name: z.string(),
  queue_public_label: z.string(),
  issued_at: QueueTimestampSchema,
  heading_ar: z.string(),
  heading_en: z.string(),
  footer_ar: z.string().nullable(),
  footer_en: z.string().nullable(),
  paper: z.enum(['80mm', '58mm']),
  output: z.enum(['print', 'qr', 'both']),
  waiting_ahead: QueueCountSchema,
  estimated_wait_minutes: QueueCountSchema.nullable(),
})

/** The ticket page is /q/ticket#<ticket_id>.<token>. */
export const QueueTicketAccessSchema = z.strictObject({ ticket_id: QueueIdSchema, token: z.string().min(1) })

export const QueueIssuedSchema = z.strictObject({
  ticket: QueueTicketSchema,
  access: QueueTicketAccessSchema,
  slip: QueueSlipSchema,
})

/** POST /queue/tickets. */
export const QueueIssueRequestSchema = z.strictObject({
  queue_id: QueueIdSchema,
  priority_id: QueueIdSchema.optional(),
  request_key: QueueRequestKeySchema.optional(),
})

/** POST /queue/tickets/{id}/transfer. */
export const QueueTransferRequestSchema = z.strictObject({ queue_id: QueueIdSchema })

/** POST /queue/points/{id}/next: `pick` narrows the call on a service whose order is `separate`. */
export const QueueNextRequestSchema = z.strictObject({ pick: z.enum(['booked', 'walk_in']).optional() })

export type QueueStep = z.infer<typeof QueueStepSchema>
export type QueueTicketAction = z.infer<typeof QueueTicketActionSchema>
export type QueueTicket = z.infer<typeof QueueTicketSchema>
export type QueueTicketList = z.infer<typeof QueueTicketListSchema>
export type QueueSlip = z.infer<typeof QueueSlipSchema>
export type QueueTicketAccess = z.infer<typeof QueueTicketAccessSchema>
export type QueueIssued = z.infer<typeof QueueIssuedSchema>
export type QueueIssueRequest = z.infer<typeof QueueIssueRequestSchema>
export type QueueTransferRequest = z.infer<typeof QueueTransferRequestSchema>
export type QueueNextRequest = z.infer<typeof QueueNextRequestSchema>
