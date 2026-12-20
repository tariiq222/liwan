import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { AUDIT_PAGE_SIZE, processChangesSchema, processLogListSchema, processReasonSchema, type ProcessChangeField, type ProcessChanges, type ProcessLogList, type ProcessReason, type ProcessStep } from '@liwan/commercial-contracts'
import { actorNames } from '../audit-feed.js'

/** What each step may say about the record it changed. A field outside its step's list is a programming error and refuses the whole write. */
const STEP_FIELDS: Record<ProcessStep, readonly ProcessChangeField[]> = {
  'receipt.uploaded': ['size_bytes'],
  'transfer.recorded': ['amount_minor', 'value_date', 'attempt_id', 'review_state'],
  'transfer.approved': ['amount_minor', 'value_date', 'attempt_id', 'review_state'],
  'transfer.rejected': ['amount_minor', 'attempt_id', 'review_state', 'order_id', 'payment_state', 'invoice_status', 'credit_note_id', 'due_at'],
  'payment.bank_transfer_received': ['amount_minor', 'value_date', 'attempt_id'],
  'invoice.replaced': ['replacement_order_id', 'replacement_invoice_id', 'due_at'],
  'invoice.voided': ['invoice_status', 'order_id'],
  'subscription.suspended': ['subscription_state'],
  'subscription.resumed': ['subscription_state'],
}

type StepInput = {
  step: ProcessStep; actor: string; customer_id: string; subject: string; reason: ProcessReason; changes: ProcessChanges
  invoice_id?: string; receipt_id?: string
  /** Operator-only detail of the audit row; the log never returns it and a customer's deletion scrubs it. */
  metadata?: Record<string, unknown>
}

/**
 * The one writer of the process log: an audit row with its customer, its reason code and its whitelisted changes, in the caller's transaction.
 * Steps of one transaction get their own moments, so the log keeps the order they happened in. Returns the step's id.
 */
export async function recordStep(client: Pick<PoolClient, 'query'>, input: StepInput): Promise<string> {
  const changes = processChangesSchema.parse(input.changes)
  const refused = Object.keys(changes).find(field => !STEP_FIELDS[input.step].includes(field as ProcessChangeField))
  if (refused) throw new Error(`process_step_field_refused: ${input.step} ${refused}`)
  const id = randomUUID()
  await client.query(`INSERT INTO audit_events(id,actor,action,step,subject,reason,metadata,customer_id,changes,invoice_id,receipt_id,created_at)
    VALUES($1,$2,$3,$3,$4,$5,$6,$7,$8,$9,$10,clock_timestamp())`,
  [id, input.actor, input.step, input.subject, processReasonSchema.parse(input.reason), JSON.stringify(input.metadata ?? {}), input.customer_id,
    JSON.stringify(changes), input.invoice_id ?? null, input.receipt_id ?? null])
  return id
}

/** The step of an unpaid replacement invoice that is no longer asked for. */
export const recordInvoiceVoided = (client: Pick<PoolClient, 'query'>, { actor, order, invoice_id, reason }: Pick<StepInput, 'actor' | 'reason'> & { order: Record<string, any>; invoice_id: string }) =>
  recordStep(client, { step: 'invoice.voided', actor, customer_id: order.customer_id, subject: invoice_id, reason,
    changes: { invoice_status: { from: 'issued', to: 'void' }, order_id: { from: null, to: order.id } }, invoice_id })

/** The step of a subscription that went read-only, or works again. */
export const recordSubscriptionState = (client: Pick<PoolClient, 'query'>, { actor, subscription, to, reason, invoice_id, metadata }: Pick<StepInput, 'actor' | 'reason' | 'invoice_id' | 'metadata'> & {
  subscription: Record<string, any>; to: string
}) => recordStep(client, { step: to === 'suspended' || to === 'cancelled' ? 'subscription.suspended' : 'subscription.resumed', actor, customer_id: subscription.customer_id, subject: subscription.id, reason,
  changes: { subscription_state: { from: subscription.state, to } }, invoice_id, metadata })

/** A customer's steps, newest first. Actor names are resolved now, so a renamed account reads with its current name. */
export async function processLog(pool: Pool, customerId: string, page: number): Promise<ProcessLogList> {
  const [rows, count] = await Promise.all([
    pool.query(`SELECT id,step,reason AS reason_code,changes,actor,invoice_id,receipt_id,created_at FROM audit_events
      WHERE customer_id=$1 AND step IS NOT NULL ORDER BY created_at DESC,id DESC LIMIT ${AUDIT_PAGE_SIZE} OFFSET $2`, [customerId, (page - 1) * AUDIT_PAGE_SIZE]),
    pool.query('SELECT count(*)::int AS total FROM audit_events WHERE customer_id=$1 AND step IS NOT NULL', [customerId]),
  ])
  const names = await actorNames(pool, rows.rows.map(row => row.actor))
  return processLogListSchema.parse({ total: count.rows[0].total,
    items: rows.rows.map(row => ({ ...row, actor_name: names.get(row.actor) ?? null, created_at: row.created_at.toISOString() })) })
}
