import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { z } from 'zod'
import { transaction } from '../db.js'
import { BUSINESS_TIME_ZONE, bankTransferClaimRequestSchema, riyadhDate, type BankTransferClaim, type BankTransferClaimRequest, type BankTransferInstructions, type InvoiceStatus } from '@liwan/commercial-contracts'
import { CommercialHttpError } from './http-error.js'
import { closeOtherAttempts, settleAttemptIn } from './payments.js'
import { enqueueOutbox } from './outbox.js'
import { cancelIntentQuietly, closeFormAttemptIn, LIVE_ATTEMPT_STATUSES, lockSettlement } from './form-payments.js'
import { recordStep } from './process-log.js'
import { collectsFirstPeriodSql, inThisLifeSql } from './first-period.js'
import { assertReceiptUsable } from './receipts.js'
import { assertNotUnderReview, claimUnderReviewSql, clearRecordedClaim } from './invoice-due.js'
import { claimView } from './invoices.js'
import type { PaymentAdapter } from './payment-adapter.js'
import { isPaidFirstOrder, requireReachableManager } from './orders.js'
import type { ProviderEvent } from './payment-adapter.js'
import { bankAccountOf, billingSettings } from './billing-settings.js'

/** A transfer the vendor saw arrive: their own reference, the exact amount, and the day the money reached the account. */
const bankTransferInputSchema = z.strictObject({
  reference: z.string().trim().min(3).max(200),
  amount: z.number().int().positive(),
  value_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
  reason: z.string().trim().min(3).max(1000).optional(),
})
export type BankTransferInput = z.infer<typeof bankTransferInputSchema>
/** A transfer sales recorded: its receipt and who recorded it. With `reviewed_by` finance confirmed the waiting claim; without it the review is still open. */
export type SalesRecording = { receipt_id: string; recorded_by: string; reviewed_by?: string }

/**
 * The one parse of a recorded transfer, for the route and for `confirmBankTransfer`. Each field has its own code, so the
 * console names what is actually wrong instead of blaming the date; anything that is not a single field is `invalid`.
 */
const TRANSFER_FIELD_CODES: Record<string, string> = { reference: 'invalid_transfer_reference', amount: 'invalid_transfer_amount', value_date: 'invalid_value_date', reason: 'invalid_transfer_reason' }
export function parseBankTransferInput(value: unknown): BankTransferInput {
  const parsed = bankTransferInputSchema.safeParse(value)
  if (parsed.success) return parsed.data
  const field = String(parsed.error.issues[0]?.path[0] ?? 'body')
  throw new CommercialHttpError(TRANSFER_FIELD_CODES[field] ?? 'invalid', 422, field)
}

export type BankTransferResult = { attempt: Record<string, unknown>; invoice_id: string; order_id: string; replay: boolean }

const attemptView = (row: Record<string, any>) => ({
  id: row.id as string, order_id: row.order_id as string, invoice_id: row.invoice_id as string,
  provider: 'bank_transfer' as const, mode: row.mode as string, provider_ref: row.provider_ref as string | null,
  status: row.status as string, amount: { minor: Number(row.amount_minor), currency: row.currency, exponent: Number(row.exponent) },
  value_date: row.value_date as string | null,
})

/** The attempt's columns with `value_date` read as text: node-postgres hands a `date` back as a local-midnight Date, which neither serializes nor formats as the calendar day. */
const ATTEMPT_COLUMNS = '*,value_date::text AS value_date'

/** A real calendar date, and never in the future: a transfer cannot have arrived tomorrow. */
function assertValueDate(value: string, today: string) {
  const parsed = new Date(`${value}T12:00:00+03:00`)
  if (!Number.isFinite(parsed.getTime()) || parsed.toISOString().slice(0, 10) !== value)
    throw new CommercialHttpError('invalid_value_date', 422, 'value_date')
  if (value > today) throw new CommercialHttpError('value_date_in_future', 422, 'value_date')
}

/**
 * A5: the value date is a real Riyadh calendar day and not in the future. Both bounds are checked before the invoice is
 * read, so a malformed date is refused without touching the row.
 *
 * A date before the invoice was issued is refused (`value_date_before_invoice`): money cannot have arrived for an invoice
 * that did not exist yet, and the refund window reads `succeeded_at`, which the value date sets, so an earlier date
 * would shorten the customer's window.
 */
export function assertValueDateForInvoice(value: string, today: string, issuedAt: Date | null) {
  assertValueDate(value, today)
  const issued = issuedAt ? riyadhDate(issuedAt) : null
  if (issued && value < issued) throw new CommercialHttpError('value_date_before_invoice', 422, 'value_date')
}

/** When the purchase was first invoiced. A replacement invoice, or a trial's first invoice issued again after a change, asks for the same money, so a transfer made for the one before still counts. */
export async function firstIssuedAt(client: Pick<PoolClient, 'query'>, invoice: Record<string, any>): Promise<Date | null> {
  return (await client.query(`SELECT min(i.issued_at) AS at FROM invoices i WHERE i.id=$1 OR (i.status='void' AND ${collectsFirstPeriodSql('$2')} AND i.order_id IN (
    SELECT r.order_id FROM renewals r JOIN orders own ON own.subscription_id=r.subscription_id JOIN subscriptions s ON s.id=r.subscription_id WHERE own.id=$2 AND ${inThisLifeSql('r.created_at', 's')})) OR i.order_id IN (
    SELECT o.id FROM orders o JOIN orders own ON own.charge_id=o.charge_id AND own.customer_id=o.customer_id WHERE own.id=$2 AND own.replaces_order_id IS NOT NULL)`, [invoice.id, invoice.order_id])).rows[0].at
}

/**
 * A5: the immutable success time of a transfer, built explicitly in Riyadh time rather than from the session timezone.
 * A bare `date + time` cast is interpreted in whatever TimeZone the connection happens to carry, so the same value
 * date would produce a different instant (and a different refund-window day) depending on the client. Noon Riyadh is
 * used because it is unambiguously inside the intended calendar day in every timezone.
 */
const RIYADH_SUCCEEDED_AT = (param: string) => `((${param}::timestamp + time '12:00') AT TIME ZONE '${BUSINESS_TIME_ZONE}')`

/**
 * Records that the vendor received one bank transfer for one issued invoice, and settles it in the SAME transaction
 * (A3): the attempt, the order's payment and fulfillment state, the paid invoice, the fulfillment job that provisions
 * the tenant and issues the manager invitation, and the audit row all commit together or not at all. Settlement is the
 * payment module's own `settleAttemptIn`, so there is one settlement implementation, not two.
 *
 * Replays: the same reference for the same invoice is a retry after a lost response. It settles the attempt if it is
 * not settled yet and answers `replay: true` only once the order really is paid.
 */
export async function confirmBankTransfer(pool: Pool, input: BankTransferInput & { invoice_id: string; operator: string; adapter?: PaymentAdapter; recording?: SalesRecording }): Promise<BankTransferResult> {
  const { recording } = input
  const parsed = parseBankTransferInput({ reference: input.reference, amount: input.amount, value_date: input.value_date, reason: input.reason })
  const today = riyadhDate(new Date())

  // A3: one lock decides who settles this invoice — the order row — and the invoice is read inside the transaction,
  // after it, so its status cannot change between the check and the write.
  const closedForms: Record<string, any>[] = []
  const settled = await transaction(pool, async client => {
    // This function is the operator's recording (a vendor route): it alone sets the flag the retiring trigger lets a bank-transfer attempt through with, so money that reached the bank can still be recorded for a customer being deleted.
    await client.query("SELECT set_config('liwan.bank_transfer_recording','on',true)")
    const head = (await client.query('SELECT order_id FROM invoices WHERE id=$1', [input.invoice_id])).rows[0]
    if (!head) throw new CommercialHttpError('not_found', 404)
    if (head.order_id) await lockSettlement(client, head.order_id)
    const order = (await client.query('SELECT * FROM orders WHERE id=$1 FOR UPDATE', [head.order_id ?? '00000000-0000-4000-8000-000000000000'])).rows[0]
    if (!order) throw new CommercialHttpError('invoice_not_payable', 409)
    const invoice = (await client.query('SELECT * FROM invoices WHERE id=$1 FOR SHARE', [head.order_id ? input.invoice_id : '00000000-0000-4000-8000-000000000000'])).rows[0]
    if (!invoice) throw new CommercialHttpError('not_found', 404)
    assertValueDateForInvoice(parsed.value_date, today, await firstIssuedAt(client, invoice))
    if (Number(invoice.total_minor) !== parsed.amount) throw new CommercialHttpError('transfer_amount_mismatch', 422)
    // Finance confirms exactly the claim it read: one decided or replaced meanwhile is no longer there to confirm.
    if (recording?.reviewed_by) {
      const claim = await client.query('SELECT 1 FROM bank_transfer_claims WHERE invoice_id=$1 AND receipt_id=$2 AND recorded_reference=$3 AND recorded_by=$4 FOR UPDATE',
        [invoice.id, recording.receipt_id, parsed.reference, recording.recorded_by])
      if (!claim.rowCount) throw new CommercialHttpError('transfer_not_pending_review', 409)
    }
    const existing = (await client.query(`SELECT ${ATTEMPT_COLUMNS},review_state FROM payment_attempts WHERE provider='bank_transfer' AND provider_ref=$1 AND review_state IS DISTINCT FROM 'rejected'`, [parsed.reference])).rows[0]
    if (existing) {
      // The same reference on another invoice is a recorded mistake; the same one on this invoice is a replay.
      if (existing.invoice_id !== invoice.id) throw new CommercialHttpError('transfer_reference_in_use', 409)
      // One transfer has one recording: sales adds no receipt to a transfer finance already recorded, and finance confirms sales' own in its review.
      if (recording && !existing.review_state) throw new CommercialHttpError('transfer_already_recorded', 409)
      if (!recording && existing.review_state === 'pending') throw new CommercialHttpError('transfer_review_pending', 409)
      return replayOf(client, existing, order)
    }
    // A3: money that arrived for an invoice that is already paid. It is not a mistake to refuse: the money is real, so
    // it is recorded as its own succeeded attempt and goes through the existing duplicate-charge path, which queues one
    // credit note for the operator to refund. The first payment, the order state and the paid invoice do not change.
    const payable = order.payment_state === 'awaiting_payment' && !order.cancelled
    // A transfer sales claims is not money the bank showed, so on a paid order it is refused, never queued as a duplicate to refund.
    if (recording && !recording.reviewed_by && !payable) throw new CommercialHttpError('order_not_payable', 409)
    // Nor does a second record stand beside the transfer under review: the review is the one place it is confirmed.
    if (!recording?.reviewed_by) await assertNotUnderReview(client, { invoice_id: invoice.id })
    if (isPaid(order)) {
      // Money confirmed by the review of a transfer that waited while a card paid the invoice is a second payment too.
      const duplicate = await recordDuplicateTransfer(client, { invoice, order, parsed, operator: input.operator, recording })
      if (recording) await recordConfirmation(client, { invoice, order, parsed, operator: input.operator, recording, attemptId: duplicate.attempt.id })
      return { ...duplicate, replay: false }
    }
    // An order cancelled while its transfer waited has received confirmed money: the settlement sends it back like any payment after a cancellation.
    if (!payable && !(recording?.reviewed_by && order.payment_state === 'awaiting_payment')) throw new CommercialHttpError('order_not_payable', 409)
    // A4/A7: the same reachable-manager predicate the order and a payment attempt use, with the subscription fulfilment
    // will apply, so a bank transfer cannot pay an order whose activation could never invite a manager.
    if (isPaidFirstOrder({ kind: order.kind }, Number(order.due_now_minor), order.expected_applied_revision_id)) {
      const customer = (await client.query('SELECT * FROM customers WHERE id=$1', [order.customer_id])).rows[0]
      const subscription = (await client.query('SELECT id,tenant_id FROM subscriptions WHERE id=$1', [order.subscription_id])).rows[0]
      await requireReachableManager(client, customer, subscription)
    }
    if (payable && invoice.status !== 'issued') throw new CommercialHttpError('invoice_not_payable', 409)
    if (recording) {
      await assertNoSavedCardCharge(client, order.id)
      await assertReceiptUsable(client, { receipt_id: recording.receipt_id, invoice_id: invoice.id })
    }
    // A2: `payment_attempts_one_live` allows one open attempt per order, and a customer who abandoned a card checkout
    // leaves a `created`/`redirected` row behind. The transfer is reserved `pending`, so those stale attempts are closed
    // first — in this transaction, so a failure below puts them back.
    await client.query("UPDATE payment_attempts SET status='failed', updated_at=now() WHERE order_id=$1 AND status IN ('created','redirected','unknown')", [order.id])
    // An embedded card form the customer opened is `pending` and also holds `payment_attempts_one_live`. The money is already in the bank, so
    // the form is retired like any sibling of a paid order (no refusal): a card payment that still arrives on it is settled later as a duplicate charge.
    const forms = (await client.query("SELECT * FROM payment_attempts WHERE order_id=$1 AND kind='form' AND status='pending' FOR UPDATE", [order.id])).rows
    for (const form of forms) if (await closeFormAttemptIn(client, form, 'order_paid', false)) closedForms.push(form)
    // The attempt is reserved NOT settled: apply (below) is what flips it to succeeded and pays the order.
    // succeeded_at is the value date: the day the money reached the account, not the day it was recorded. apply()
    // keeps the first value it finds, so this survives the settlement that follows.
    const row = (await client.query(`INSERT INTO payment_attempts(id,order_id,invoice_id,provider,mode,provider_ref,amount_minor,currency,exponent,status,value_date,succeeded_at,kind,
        receipt_id,recorded_by,review_state,reviewed_by,reviewed_at)
      VALUES($1,$2,$3,'bank_transfer','live',$4,$5,$6,$7,'pending',$8::date,${RIYADH_SUCCEEDED_AT('$8')},'bank_transfer',
        $9,$10,$11,$12,CASE WHEN $12::text IS NOT NULL THEN now() END) RETURNING ${ATTEMPT_COLUMNS}`,
    [randomUUID(), order.id, invoice.id, parsed.reference, Number(invoice.total_minor), invoice.currency, Number(invoice.exponent), parsed.value_date,
      recording?.receipt_id ?? null, recording?.recorded_by ?? null, recording ? recording.reviewed_by ? 'approved' : 'pending' : null, recording?.reviewed_by ?? null])).rows[0]
    const outcome = await settleAttemptIn(client, transferEvent(row))
    if (outcome !== 'accepted') throw new CommercialHttpError('order_not_payable', 409)
    // The settlement can send the money back instead of activating (an expired checkout, a top-up past its limit). Unconfirmed money must never reach that queue.
    if (recording && !recording.reviewed_by && !(await client.query(`SELECT 1 FROM orders o WHERE o.id=$1 AND o.payment_state='paid' AND o.fulfillment_state<>'failed'
      AND NOT EXISTS (SELECT 1 FROM invoice_adjustments n WHERE n.invoice_id=$2 AND n.kind='credit_note' AND n.status<>'void')`, [order.id, invoice.id])).rowCount) throw new CommercialHttpError('order_not_payable', 409)
    await recordConfirmation(client, { invoice, order, parsed, operator: input.operator, recording, attemptId: row.id })
    const after = (await client.query(`SELECT ${ATTEMPT_COLUMNS} FROM payment_attempts WHERE id=$1`, [row.id])).rows[0]
    return { attempt: after, order_id: order.id as string, replay: false }
  }).catch(error => {
    // Two recordings of one reference for different invoices can both pass the check above; the unique index decides, and the loser is the same mistake the check names.
    if ((error as { code?: string }).code === '23505' && (error as { constraint?: string }).constraint === 'payment_attempts_provider_ref') throw new CommercialHttpError('transfer_reference_in_use', 409)
    throw error
  })
  // After the commit: an open Moyasar attempt on the same order must not stay payable and later become an
  // unrefundable duplicate. This needs the provider, so it cannot live inside the transaction.
  if (input.adapter) for (const form of closedForms) await cancelIntentQuietly(input.adapter, form.provider_intent_ref)
  if (!settled.replay && input.adapter && settled.attempt.status === 'succeeded') {
    try { await closeOtherAttempts(pool, input.adapter, transferEvent(settled.attempt)) } catch { /* the reconciler retries a closing it could not make */ }
  }
  return { attempt: attemptView(settled.attempt), invoice_id: input.invoice_id, order_id: settled.order_id, replay: settled.replay }
}

/** A saved-card charge whose outcome is not known yet may have taken the money: a transfer nobody confirmed does not settle the invoice over it. */
export async function assertNoSavedCardCharge(client: PoolClient, orderId: string) {
  if ((await client.query("SELECT 1 FROM payment_attempts WHERE order_id=$1 AND kind='saved_card' AND status = ANY($2::text[])", [orderId, LIVE_ATTEMPT_STATUSES])).rowCount)
    throw new CommercialHttpError('payment_in_progress', 409)
}

/** The log step of a transfer that was recorded or confirmed. A confirmed review ends the claim that waited for it. */
async function recordConfirmation(client: PoolClient, { invoice, order, parsed, operator, recording, attemptId }: { invoice: Record<string, any>; order: Record<string, any>; parsed: BankTransferInput; operator: string; recording?: SalesRecording; attemptId: string }) {
  const step = !recording ? 'payment.bank_transfer_received' : recording.reviewed_by ? 'transfer.approved' : 'transfer.recorded'
  await recordStep(client, { step, actor: operator, customer_id: order.customer_id, subject: order.id, reason: step === 'transfer.recorded' ? 'recorded' : 'confirmed',
    changes: { amount_minor: { from: null, to: Number(invoice.total_minor) }, value_date: { from: null, to: parsed.value_date }, attempt_id: { from: null, to: attemptId },
      ...(recording ? { review_state: recording.reviewed_by ? { from: 'pending', to: 'approved' } : { from: null, to: 'pending' } } : {}) },
    invoice_id: invoice.id, receipt_id: recording?.receipt_id, metadata: recording ? {} : { reference: parsed.reference, ...(parsed.reason ? { operator_reason: parsed.reason } : {}) } })
  if (recording?.reviewed_by) await clearRecordedClaim(client, invoice.id)
}

/** A paid order: a second transfer for it is a duplicate, not a new payment. */
const isPaid = (order: Record<string, any>) => ['paid', 'refund_pending', 'refunded'].includes(order.payment_state)

/**
 * A3: a transfer that arrived on an already-paid order. It is stored as its own succeeded attempt with its own
 * provider_ref (the reference index keeps the two apart), audited as `payment.bank_transfer_duplicate`, and queued on
 * the same `reconcile.refund` path a second provider charge takes, so `processRefundOutbox` writes the one system credit
 * note for it. Nothing about the first payment, the order or the invoice moves — which is exactly how the duplicate
 * provider charge behaves, and why the first payment stays the customer's first.
 */
async function recordDuplicateTransfer(client: PoolClient, input: { invoice: Record<string, any>; order: Record<string, any>; parsed: BankTransferInput; operator: string; recording?: SalesRecording }) {
  const { invoice, order, parsed, operator, recording } = input
  const row = (await client.query(`INSERT INTO payment_attempts(id,order_id,invoice_id,provider,mode,provider_ref,amount_minor,currency,exponent,status,value_date,succeeded_at,kind,
      receipt_id,recorded_by,review_state,reviewed_by,reviewed_at)
    VALUES($1,$2,$3,'bank_transfer','live',$4,$5,$6,$7,'succeeded',$8::date,${RIYADH_SUCCEEDED_AT('$8')},'bank_transfer',
      $9,$10,CASE WHEN $11::text IS NOT NULL THEN 'approved' END,$11,CASE WHEN $11::text IS NOT NULL THEN now() END) RETURNING ${ATTEMPT_COLUMNS}`,
  [randomUUID(), order.id, invoice.id, parsed.reference, Number(invoice.total_minor), invoice.currency, Number(invoice.exponent), parsed.value_date,
    recording?.receipt_id ?? null, recording?.recorded_by ?? null, recording?.reviewed_by ?? null])).rows[0]
  const reason = `duplicate bank transfer — manual review (attempt ${row.id})`
  const eventId = `bank-transfer-duplicate:${row.id}`
  // Same dedupe key shape as the provider's duplicate path: one outbox row per duplicate attempt, so a retry of this
  // route (which cannot happen for a new reference, but could after a lost response) never queues a second note.
  const inserted = await enqueueOutbox(client, { kind: 'reconcile.refund', aggregate_id: order.id, dedupe_key: eventId,
    payload: { order_id: order.id, attempt_id: row.id, reference: parsed.reference, duplicate: true } })
  if (inserted) await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
    [randomUUID(), operator, 'payment.bank_transfer_duplicate', order.id, reason,
      JSON.stringify({ attempt_id: row.id, invoice_id: invoice.id, reference: parsed.reference, amount_minor: Number(invoice.total_minor), value_date: parsed.value_date })])
  return { attempt: row, order_id: order.id as string }
}

/** A retry with the same reference. Settles an attempt whose settlement was lost; a replay once the order is paid. */
async function replayOf(client: PoolClient, existing: Record<string, any>, order: Record<string, any>) {
  // Only the attempt that paid the order is a replay. A duplicate transfer (or any sibling attempt) is already
  // succeeded while the order is paid by another attempt: answering `replay: true` would claim this reference paid it.
  if (existing.status === 'succeeded' && order.paid_attempt_id === existing.id) return { attempt: existing, order_id: order.id as string, replay: true }
  if (existing.status === 'succeeded') return { attempt: existing, order_id: order.id as string, replay: false }
  // The reservation committed but the settlement did not: the money is recorded and the order is still open.
  if (order.payment_state === 'awaiting_payment' && !order.cancelled) {
    const outcome = await settleAttemptIn(client, transferEvent(existing))
    if (outcome !== 'accepted') throw new CommercialHttpError('order_not_payable', 409)
    const after = (await client.query(`SELECT ${ATTEMPT_COLUMNS} FROM payment_attempts WHERE id=$1`, [existing.id])).rows[0]
    return { attempt: after, order_id: order.id as string, replay: after.status === 'succeeded' }
  }
  throw new CommercialHttpError('order_not_payable', 409)
}

/** The provider event that settles one bank-transfer attempt; its success time is the value date, not the recording. */
function transferEvent(attempt: Record<string, any>): ProviderEvent {
  return {
    provider: 'bank_transfer', event_id: `bank-transfer:${attempt.provider_ref}`, provider_ref: attempt.provider_ref as string,
    payment_id: null, attempt_id: attempt.id as string, merchant_account: 'bank', live: true, status: 'succeeded',
    amount: { minor: Number(attempt.amount_minor), currency: attempt.currency as string, exponent: Number(attempt.exponent) },
    occurred_at: `${attempt.value_date}T00:00:00+03:00`, raw_type: 'bank_transfer_received',
  }
}

/** `value_date` is a `date` column: node-postgres hands it back as a local-midnight Date, so it is read as text. */
const CLAIM_COLUMNS = 'invoice_id,value_date::text AS value_date,sender_reference,claimed_at'

export function parseBankTransferClaimInput(value: unknown): BankTransferClaimRequest {
  const parsed = bankTransferClaimRequestSchema.safeParse(value)
  if (parsed.success) return parsed.data
  throw new CommercialHttpError(String(parsed.error.issues[0]?.path[0]) === 'sender_reference' ? 'invalid_sender_reference' : 'invalid_value_date', 422, String(parsed.error.issues[0]?.path[0] ?? 'body'))
}

/**
 * A customer says it made the transfer for one of its own issued invoices. This only records the claim for the vendor
 * to see: nothing is paid and the amount rule of `confirmBankTransfer` is untouched. One row per invoice, so a second
 * claim while the invoice is open corrects the first (the original `claimed_at` stays: "waiting since" does not reset).
 * The invoice row is locked, so a claim cannot slip in after the vendor confirmed the transfer.
 */
export async function claimBankTransfer(pool: Pool, input: { invoice_id: string; customer_id: string; body: unknown }): Promise<BankTransferClaim> {
  const body = parseBankTransferClaimInput(input.body)
  return transaction(pool, async client => {
    const invoice = (await client.query('SELECT * FROM invoices WHERE id=$1 AND customer_id=$2 FOR UPDATE', [input.invoice_id, input.customer_id])).rows[0]
    if (!invoice) throw new CommercialHttpError('not_found', 404)
    if (invoice.status !== 'issued') throw new CommercialHttpError('invoice_not_payable', 409)
    assertValueDateForInvoice(body.value_date, riyadhDate(new Date()), await firstIssuedAt(client, invoice))
    // A transfer sales recorded for the invoice stays beside the customer's own word: neither replaces the other.
    const row = (await client.query(`INSERT INTO bank_transfer_claims(invoice_id,value_date,sender_reference) VALUES($1,$2::date,$3)
      ON CONFLICT (invoice_id) DO UPDATE SET value_date=EXCLUDED.value_date,sender_reference=EXCLUDED.sender_reference,updated_at=now(),
        claimed_at=CASE WHEN bank_transfer_claims.value_date IS NULL THEN now() ELSE bank_transfer_claims.claimed_at END RETURNING ${CLAIM_COLUMNS}`, [invoice.id, body.value_date, body.sender_reference || null])).rows[0]
    return claimView(row)!
  })
}

/** What the customer itself said about one invoice, or null. What sales recorded for it is not the customer's claim. */
export async function claimOf(pool: Pick<Pool, 'query'>, invoiceId: string): Promise<BankTransferClaim | null> {
  return claimView((await pool.query(`SELECT ${CLAIM_COLUMNS} FROM bank_transfer_claims WHERE invoice_id=$1 AND value_date IS NOT NULL`, [invoiceId])).rows[0])
}

/** What a customer sees to make a transfer: the amount, the invoice reference, the vendor's own account (null only while a receipt waits for review with no account configured), its own claim, if any, and whether a receipt sales recorded for it is under review (never what sales typed). */
export async function bankTransferInstructions(pool: Pool, input: { invoice_id: string; customer_id?: string }): Promise<BankTransferInstructions> {
  const args: unknown[] = [input.invoice_id]
  let where = 'id=$1'
  if (input.customer_id) { args.push(input.customer_id); where += ' AND customer_id=$2' }
  const invoice = (await pool.query(`SELECT * FROM invoices WHERE ${where}`, args)).rows[0]
  if (!invoice) throw new CommercialHttpError('not_found', 404)
  const account = bankAccountOf(await billingSettings(pool))
  const underReview: boolean = (await pool.query(`SELECT ${claimUnderReviewSql('$1')} AS waiting`, [invoice.id])).rows[0].waiting
  // With no account the customer is still told that a receipt waits for finance (there is nothing else to show); otherwise it is not available.
  if (!account && !underReview) throw new CommercialHttpError('bank_account_unavailable', 409)
  return { invoice_id: invoice.id as string, status: invoice.status as InvoiceStatus, reference: (invoice.number ?? invoice.id) as string,
    amount_minor: Number(invoice.total_minor), currency: invoice.currency as string, exponent: Number(invoice.exponent),
    bank: account, claim: await claimOf(pool, invoice.id),
    transfer_under_review: underReview }
}
