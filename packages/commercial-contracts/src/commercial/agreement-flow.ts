import { z } from 'zod'
import { moneySchema } from './schemas.js'

/**
 * Where a deal stands: whose turn it is, since when, what comes next and why. The server works it out once and both screens render it; neither derives a
 * stage or a turn of its own.
 */

const instant = z.iso.datetime()

/** A seller, approver or owner as the console shows them: the display name only, never an e-mail. */
export const agreementActorSchema = z.strictObject({ id: z.number().int().positive(), display_name: z.string() })

/** What the screens call an agreement. `awaiting_approval` is a draft the owner has to approve and did not send back; `scheduled` is an issued one that starts on the renewal day. */
export const agreementStageSchema = z.enum(['draft', 'awaiting_approval', 'issued', 'scheduled', 'active', 'superseded', 'withdrawn', 'ended'])
export const agreementTurnSchema = z.enum(['seller', 'owner', 'customer', 'finance', 'system', 'none'])
export const agreementNextSchema = z.enum(['issue', 'approve', 'revise', 'pay', 'review_transfer', 'deliver', 'repair_delivery', 'first_invoice', 'start_at_renewal', 'fit_usage', 'withdraw', 'none'])
/**
 * `ending`: the subscription ends or the workspace is being deleted, so nothing comes next for the agreement and nobody has a turn. `setup_delayed`: a deal paid to open
 * a workspace that its setup has not reached; `on` is the day its money goes back by itself, null when it will not (the setup may
 * have written, it is still running, or finance has not confirmed the payment) and the team contacts the customer. `setup_overdue`: the same past its 72 hours
 * with no refund coming; `since` is when the window closed.
 */
export const agreementFlowReasonSchema = z.enum([
  'below_floor', 'no_guide_price', 'ai_above_default', 'returned', 'approved', 'trial', 'transfer_under_review', 'transfer_rejected', 'refunded', 'delivery_stalled', 'setup_delayed', 'setup_overdue', 'above_usage', 'deferred', 'usage_unknown', 'ending',
])

/** The limit a scheduled agreement would put the customer above: what they use, what was agreed and when the use was counted. */
export const agreementLimitSchema = z.strictObject({ key: z.string().min(1), used: z.number().int().min(0), agreed: z.number().int().min(0), observed_at: instant })
/** The owner sent the draft back. The customer never sees that, nor why. */
export const agreementReturnSchema = z.strictObject({ by: agreementActorSchema, at: instant, reason: z.string() })

const when = {
  /** When this turn began. */
  since: instant,
  /** The day the next thing happens by itself: the renewal of a running or scheduled agreement, the end of a trial, the day an invoice is due (`next: pay`), the last Riyadh day of service (`reason: ending`), the day an undelivered opening deal is refunded (`reason: setup_delayed`). Null when nothing is dated. */
  on: z.string().regex(/^\d{4}-\d{2}-\d{2}$/).nullable(),
  /** The stored total of the invoice or order this turn is about: an open invoice, one under review, or the order on its way. A screen shows it and works out no due amount of its own. Null when there is none. */
  amount: moneySchema.nullable(),
  /** The order `amount` belongs to and its invoice: what paying, reviewing or opening this turn leads to. Null with it; an order that asks nothing has no invoice. */
  order_id: z.string().min(1).nullable(),
  invoice_id: z.string().min(1).nullable(),
  limit: agreementLimitSchema.nullable(),
}
const ABOVE = ['above_usage', 'deferred']
const limitFits = ({ reason, limit }: { reason: string | null; limit: unknown }) => limit === null ? reason !== 'above_usage' : reason !== null && ABOVE.includes(reason)
const LIMIT_MISMATCH = 'agreement_flow_limit_mismatch'
const referenceFits = ({ amount, order_id, invoice_id }: { amount: unknown; order_id: string | null; invoice_id: string | null }) => (amount === null) === (order_id === null) && (invoice_id === null || order_id !== null)
const REFERENCE_MISMATCH = 'agreement_flow_reference_mismatch'

/** The console's view. `refunded` names money that went back undelivered, so sales withdraws the deal. */
export const agreementFlowSchema = z.strictObject({
  stage: agreementStageSchema, turn: agreementTurnSchema, next: agreementNextSchema, reason: agreementFlowReasonSchema.nullable(), returned: agreementReturnSchema.nullable(), ...when,
}).refine(limitFits, { path: ['limit'], message: LIMIT_MISMATCH })
  .refine(referenceFits, { path: ['order_id'], message: REFERENCE_MISMATCH })
  .refine(f => (f.reason === 'returned') === (f.returned !== null), { path: ['returned'], message: 'agreement_flow_return_mismatch' })

/**
 * The tenant's view of the same: what they have to do, or that they wait. `refunded`: the whole payment of `amount` was returned before the agreement started, and sales decides what follows.
 * `setup_delayed`: the setup of what was paid for takes longer; `on`, the day the money goes back, is told only from a day after the payment and only when it
 * will; without it the team contacts the customer. `setup_overdue`: its time passed with no refund coming, and the team contacts the customer.
 */
export const customerAgreementFlowSchema = z.strictObject({
  turn: z.enum(['customer', 'vendor', 'none']), next: z.enum(['pay', 'wait', 'fit_usage', 'none']), reason: z.enum(['under_review', 'refunded', 'setup_delayed', 'setup_overdue', 'above_usage', 'deferred', 'ending']).nullable(), ...when,
}).refine(limitFits, { path: ['limit'], message: LIMIT_MISMATCH })
  .refine(referenceFits, { path: ['order_id'], message: REFERENCE_MISMATCH })

export type AgreementStage = z.infer<typeof agreementStageSchema>
export type AgreementFlowReason = z.infer<typeof agreementFlowReasonSchema>
export type AgreementLimit = z.infer<typeof agreementLimitSchema>
export type AgreementFlow = z.infer<typeof agreementFlowSchema>
export type CustomerAgreementFlow = z.infer<typeof customerAgreementFlowSchema>
