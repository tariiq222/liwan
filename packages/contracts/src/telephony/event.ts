import { z } from 'zod'
import { TelephonyExtensionNumberSchema } from './extension'
import { TelephonyIdSchema } from './shared'

/**
 * The body `pbx-agent` posts to `POST /api/v1/telephony/events` (design 4.5).
 *
 * The agent builds one envelope for both the live FreeSWITCH ESL stream (`esl`) and the CDR reconciliation pass
 * (`cdr`), so a recovered call and a live one are described the same way. `event_id` is assigned when the event enters
 * the agent's durable queue and never changes on a retry: the route is idempotent on it. Numbers travel raw; E164
 * normalisation belongs to Odoo, which owns the contact matching.
 *
 * `call.recording` is present on one event per recorded call only: when a leg of the call has ended and the agent
 * finds the call's recording file, it repeats that leg's end event with `recording: 'ready'` and nothing else
 * changed, so the call moves nowhere and only its recording state does.
 *
 * A queue call is keyed by the caller's UUID as `linkedid`, and from `answered` on its party fields name the answering
 * agent's extension; an offer nobody answered is not a call. The envelope carries `offer` instead of `call` for such a
 * missed offer, and `agent` when the phone system changes an agent's status itself.
 */
export const TelephonyEventSourceSchema = z.enum(['esl', 'cdr'])

export const TelephonyEventCallStateSchema = z.enum([
  'ringing',
  'answered',
  'ended',
  'missed',
  'rejected',
  'failed',
])

export const TelephonyEventCallSchema = z
  .strictObject({
    linkedid: z.string().min(1).max(64),
    uniqueid: z.string().min(1).max(64),
    channel: z.string().max(128).nullable(),
    direction: z.enum(['in', 'out', 'internal']),
    caller_number: z.string().max(32).nullable(),
    connected_number: z.string().max(32).nullable(),
    dialed_exten: z.string().max(32).nullable(),
    state: TelephonyEventCallStateSchema,
    started_at: z.string().datetime({ offset: false }).nullable(),
    answered_at: z.string().datetime({ offset: false }).nullable(),
    ended_at: z.string().datetime({ offset: false }).nullable(),
    recording: z.literal('ready').optional(),
    line_id: TelephonyIdSchema.nullable(),
    queue_id: TelephonyIdSchema.nullable(),
    wait_seconds: z.number().int().nonnegative().nullable(),
    queue_outcome: z.enum(['answered', 'abandoned', 'timeout', 'overflow', 'callback_requested']).nullable(),
  })
  .describe('One channel\'s transition as the agent saw it')

export const TelephonyEventAgentSchema = z
  .strictObject({
    extension: TelephonyExtensionNumberSchema,
    status: z.literal('break'),
    auto_reason: z.literal('missed_calls'),
    changed_at: z.string().datetime({ offset: false }),
  })
  .describe('An agent the phone system put on break by itself')

export const TelephonyEventOfferSchema = z
  .strictObject({
    extension: TelephonyExtensionNumberSchema,
    queue_id: TelephonyIdSchema,
    outcome: z.literal('missed'),
    offered_at: z.string().datetime({ offset: false }),
  })
  .describe('A queue call offered to an agent who did not answer it')

const envelope = {
  event_id: z.string().min(1).max(64),
  database: z.string().min(1).max(64),
  occurred_at: z.string().datetime({ offset: false }),
  source: TelephonyEventSourceSchema,
  reconciled: z.boolean(),
}

export const TelephonyEventSchema = z
  .union([
    z.strictObject({ ...envelope, call: TelephonyEventCallSchema }),
    z.strictObject({ ...envelope, agent: TelephonyEventAgentSchema }),
    z.strictObject({ ...envelope, offer: TelephonyEventOfferSchema }),
  ])
  .describe('One event of the machine route: exactly one of `call`, `agent` or `offer`')

export type TelephonyEvent = z.infer<typeof TelephonyEventSchema>
export type TelephonyEventCall = z.infer<typeof TelephonyEventCallSchema>
export type TelephonyEventAgent = z.infer<typeof TelephonyEventAgentSchema>
export type TelephonyEventOffer = z.infer<typeof TelephonyEventOfferSchema>
