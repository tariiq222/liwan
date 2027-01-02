import { z } from 'zod'

// The shift bridge routes (odoo-addons/liwan_hr_inbox): an inbox agent whose working time HR owns. Every schema mirrors
// the bridge's serializers exactly (strict objects); the bell row is loose, as the notification list sends it.

const Id = z.number().int().positive()
const Count = z.number().int().nonnegative()
const Clock = z.string().regex(/^([01]\d|2[0-3]):[0-5]\d$|^24:00$/)
const IsoDate = z.iso.date()
const UtcDateTime = z.string().regex(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/)

/** A change of an agent's working time asked of HR, as its requester sees it; until HR decides they may withdraw it (`can_withdraw`). */
export const InboxShiftRequestSchema = z.strictObject({
  id: Id,
  date_start: IsoDate,
  date_end: IsoDate.nullable(),
  note: z.string(),
  state: z.enum(['pending', 'applied', 'rejected', 'withdrawn']),
  rejection_reason: z.string().nullable(),
  can_withdraw: z.boolean(),
  created_at: UtcDateTime,
})

/**
 * `GET /inbox/agents/<id>/shift-source`: `week` is empty unless HR owns the hours. `request` is the caller's latest, and it
 * stays once HR no longer owns the person. `can_request` is false then, and always for vendor support.
 */
export const InboxAgentShiftSourceSchema = z.strictObject({
  managed_by: z.enum(['inbox', 'hr']),
  week: z.array(z.strictObject({ date: IsoDate, shifts: z.array(z.strictObject({ from: Clock, to: Clock })) })),
  request: InboxShiftRequestSchema.nullable(),
  can_request: z.boolean(),
})

/** `POST /inbox/agents/<id>/shift-requests`. */
export const InboxShiftRequestCreateSchema = z.strictObject({
  date_start: IsoDate,
  date_end: IsoDate.optional(),
  note: z.string().trim().min(1).max(1000),
})

/** `GET /inbox/hr/shift-ownership`: the company's reply agents and how many of them HR owns. */
export const InboxShiftOwnershipSchema = z.strictObject({ agents: Count, managed_by_hr: Count })

export const InboxShiftRequestDecidedBellKindSchema = z.literal('inbox.shift_request_decided')

/** The outcome for a requester without HR rights: `title` is the employee's name and `user_id` the agent, when one is known. */
export const InboxShiftRequestDecidedBellRowSchema = z.looseObject({
  id: Id,
  kind: InboxShiftRequestDecidedBellKindSchema,
  request_id: Id,
  user_id: Id.nullable(),
  title: z.string(),
  outcome: z.enum(['applied', 'rejected']),
  reason: z.string().nullable(),
  created_at: z.string(),
  is_read: z.boolean(),
})

export type InboxShiftRequest = z.infer<typeof InboxShiftRequestSchema>
export type InboxAgentShiftSource = z.infer<typeof InboxAgentShiftSourceSchema>
export type InboxShiftRequestCreate = z.infer<typeof InboxShiftRequestCreateSchema>
export type InboxShiftOwnership = z.infer<typeof InboxShiftOwnershipSchema>
export type InboxShiftRequestDecidedBellRow = z.infer<typeof InboxShiftRequestDecidedBellRowSchema>
