import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { riyadhDate, type RecordedTransferRequest, type RecordedTransferResult, type TransferRejectionReason, type TransferReviewRequest, type TransferReviewResult } from '@liwan/commercial-contracts'
import { transaction } from '../db.js'
import { markTopupRefunded } from './ai-ledger.js'
import { isTopupOrder } from './topup-order.js'
import { enqueueBillingNotice } from './billing-notices.js'
import { assertNoSavedCardCharge, assertValueDateForInvoice, confirmBankTransfer, firstIssuedAt } from './bank-transfer.js'
import { billingSettings } from './billing-settings.js'
import { lockSettlement } from './form-payments.js'
import { issueInvoiceFromCharge } from './invoices.js'
import { releasePeriodsOf } from './customer-return.js'
import { clearCustomerClaim, clearRecordedClaim, invoiceDueSql, transferRejectedSql } from './invoice-due.js'
import { CommercialHttpError } from './http-error.js'
import { closeUndelivered } from './paid-fulfillment-recovery.js'
import type { PaymentAdapter } from './payment-adapter.js'
import { closeAttemptsForReview } from './payments.js'
import { recordStep } from './process-log.js'
import { assertReceiptUsable } from './receipts.js'
import { storedCharge } from './stored-charge.js'
import { logCode } from '../log-text.js'
import { assertCustomerNotRetiring } from './tenant-deletion-read.js'

/** Time to pay after finance rejects a transfer (owner decision 2026-12-19). */
const REJECTED_DUE_MS = 3 * 86_400_000

/** Sales records the transfer of one invoice with its receipt. The billing setting decides whether that activates the account now or waits for finance. */
export async function recordSalesTransfer(pool: Pool, input: { invoice_id: string; actor: string; body: RecordedTransferRequest; adapter?: PaymentAdapter }): Promise<RecordedTransferResult> {
  const { receipt_id, ...transfer } = input.body
  if ((await billingSettings(pool)).transfer_activation === 'on_finance_confirm') return holdForReview(pool, input)
  const recorded = await confirmBankTransfer(pool, { ...transfer, invoice_id: input.invoice_id, operator: input.actor, adapter: input.adapter, recording: { receipt_id, recorded_by: input.actor } })
  return { invoice_id: recorded.invoice_id, order_id: recorded.order_id, state: 'activated', replay: recorded.replay }
}

/** The order columns other modules ask for by name. */
type LockedOrder = Record<string, any> & { id: string; subscription_id: string; target_revision_id: string; idempotency_key: string }
type LockedInvoice = { order: LockedOrder; invoice: Record<string, any> }
/** Customer, subscription, order, invoice: the lock order of every settlement. */
async function lockInvoice(client: PoolClient, invoiceId: string): Promise<LockedInvoice> {
  const head = (await client.query('SELECT order_id FROM invoices WHERE id=$1', [invoiceId])).rows[0]
  if (!head) throw new CommercialHttpError('not_found', 404)
  if (!head.order_id) throw new CommercialHttpError('invoice_not_payable', 409)
  await lockSettlement(client, head.order_id)
  const order = (await client.query('SELECT * FROM orders WHERE id=$1 FOR UPDATE', [head.order_id])).rows[0]
  return { order, invoice: (await client.query('SELECT * FROM invoices WHERE id=$1 FOR UPDATE', [invoiceId])).rows[0] }
}

/** Keeps the transfer beside the invoice until finance decides. Nothing is paid, nothing activates, and the invoice's own deadline stops if this is its first recording. */
async function holdForReview(pool: Pool, { invoice_id, actor, body, adapter }: { invoice_id: string; actor: string; body: RecordedTransferRequest; adapter?: PaymentAdapter }): Promise<RecordedTransferResult> {
  const held = await transaction<RecordedTransferResult>(pool, async client => {
    const { order, invoice } = await lockInvoice(client, invoice_id)
    const waiting = (await client.query('SELECT receipt_id,recorded_reference FROM bank_transfer_claims WHERE invoice_id=$1 AND receipt_id IS NOT NULL', [invoice.id])).rows[0]
    if (order.payment_state !== 'awaiting_payment' || order.cancelled || invoice.status !== 'issued') throw new CommercialHttpError('order_not_payable', 409)
    if (waiting) {
      if (waiting.receipt_id !== body.receipt_id || waiting.recorded_reference !== body.reference) throw new CommercialHttpError('transfer_review_pending', 409)
      return { invoice_id: invoice.id, order_id: order.id, state: 'awaiting_review', replay: true }
    }
    await assertNoSavedCardCharge(client, order.id)
    assertValueDateForInvoice(body.value_date, riyadhDate(new Date()), await firstIssuedAt(client, invoice))
    if (Number(invoice.total_minor) !== body.amount) throw new CommercialHttpError('transfer_amount_mismatch', 422, 'amount')
    if ((await client.query("SELECT 1 FROM payment_attempts WHERE provider='bank_transfer' AND provider_ref=$1 AND review_state IS DISTINCT FROM 'rejected'", [body.reference])).rowCount)
      throw new CommercialHttpError('transfer_reference_in_use', 409)
    await assertReceiptUsable(client, { receipt_id: body.receipt_id, invoice_id: invoice.id })
    await client.query(`INSERT INTO bank_transfer_claims(invoice_id,recorded_value_date,recorded_reference,receipt_id,recorded_by,recorded_at) VALUES($1,$2::date,$3,$4,$5,now())
      ON CONFLICT (invoice_id) DO UPDATE SET recorded_value_date=EXCLUDED.recorded_value_date,recorded_reference=EXCLUDED.recorded_reference,receipt_id=EXCLUDED.receipt_id,
        recorded_by=EXCLUDED.recorded_by,recorded_at=EXCLUDED.recorded_at,updated_at=now()`, [invoice.id, body.value_date, body.reference, body.receipt_id, actor])
    await recordStep(client, { step: 'transfer.recorded', actor, customer_id: order.customer_id, subject: order.id, reason: 'recorded',
      changes: { amount_minor: { from: null, to: body.amount }, value_date: { from: null, to: body.value_date }, review_state: { from: null, to: 'pending' } },
      invoice_id: invoice.id, receipt_id: body.receipt_id })
    return { invoice_id: invoice.id, order_id: order.id, state: 'awaiting_review', replay: false }
  })
  // The recording stands whatever the provider answers; an attempt that could not be closed stays for the reconciler.
  if (adapter) try { await closeAttemptsForReview(pool, adapter, held.order_id) } catch (error) { console.error('[transfer-review] open payments of order %s not closed (%s)', held.order_id, logCode(error)) }
  return held
}

type ReviewInput = { invoice_id: string; reviewer: string; review: TransferReviewRequest; adapter?: PaymentAdapter; now?: Date }

/** Finance decides a transfer sales recorded, once, and never its own. */
export async function reviewTransfer(pool: Pool, input: ReviewInput): Promise<TransferReviewResult> {
  const { invoice_id, reviewer, review, now = new Date() } = input
  const claim = (await pool.query(`SELECT k.receipt_id,k.recorded_by,k.recorded_reference,k.recorded_value_date::text AS value_date,i.total_minor
    FROM bank_transfer_claims k JOIN invoices i ON i.id=k.invoice_id WHERE k.invoice_id=$1 AND k.receipt_id IS NOT NULL`, [invoice_id])).rows[0]
  if (!claim) return transaction(pool, client => reviewActivated(client, input))
  assertOtherReviewer(claim.recorded_by, reviewer)
  if (review.decision === 'approve') {
    await confirmBankTransfer(pool, { invoice_id, operator: reviewer, adapter: input.adapter, reference: claim.recorded_reference, amount: Number(claim.total_minor), value_date: claim.value_date,
      recording: { receipt_id: claim.receipt_id, recorded_by: claim.recorded_by, reviewed_by: reviewer } })
    return { invoice_id, decision: 'approve', replacement_invoice_id: null, due_at: null }
  }
  return transaction(pool, async client => {
    // Nothing had activated, so there is nothing to reverse: the claim goes, the same invoice stays payable and the customer gets its time to pay.
    const { order, invoice } = await lockInvoice(client, invoice_id)
    const waiting = (await client.query('SELECT 1 FROM bank_transfer_claims WHERE invoice_id=$1 AND receipt_id=$2 AND recorded_reference=$3 AND recorded_by=$4',
      [invoice.id, claim.receipt_id, claim.recorded_reference, claim.recorded_by])).rowCount
    if (!waiting) throw new CommercialHttpError('transfer_not_pending_review', 409)
    await clearRecordedClaim(client, invoice.id)
    // A card paid the invoice while the transfer waited: there is nothing left to pay or to tell.
    const due = invoice.status === 'issued' ? await extendDue(client, { order, invoice, reviewer, now }) : null
    const step = await recordStep(client, { step: 'transfer.rejected', actor: reviewer, customer_id: order.customer_id, subject: order.id, reason: review.reason_code,
      changes: { amount_minor: { from: null, to: Number(invoice.total_minor) }, review_state: { from: 'pending', to: 'rejected' },
        ...(!due || due.from.getTime() === due.to.getTime() ? {} : { due_at: { from: due.from.toISOString(), to: due.to.toISOString() } }) }, invoice_id: invoice.id, receipt_id: claim.receipt_id })
    if (due) await notifyRejected(client, { step, order, invoice_id: invoice.id, reason: review.reason_code })
    return { invoice_id, decision: 'reject', replacement_invoice_id: null, due_at: due?.to.toISOString() ?? null }
  })
}

/**
 * The time to pay after a rejected claim: the later of the invoice's due date, three days from now and the trial end, once per deal. The issued
 * invoice does not change; the later date is recorded beside it (`invoice_due_extensions`). Nothing makes the account read-only before it.
 */
async function extendDue(client: PoolClient, { order, invoice, reviewer, now }: LockedInvoice & { reviewer: string; now: Date }): Promise<{ from: Date; to: Date }> {
  const { given, due_at: from } = await dueOf(client, invoice.id)
  if (given) return { from, to: from }
  const trial = (await client.query("SELECT trial_ends_at FROM subscriptions WHERE id=$1 AND state='trialing'", [order.subscription_id])).rows[0]?.trial_ends_at as Date | null | undefined
  // The database compares with the invoice's own date: it keeps microseconds, which a Date loses.
  const to = (await client.query(`INSERT INTO invoice_due_extensions(invoice_id,due_at,created_by) SELECT id,GREATEST(due_at,$2::timestamptz),$3 FROM invoices WHERE id=$1 RETURNING due_at`,
    [invoice.id, new Date(Math.max(now.getTime() + REJECTED_DUE_MS, trial?.getTime() ?? 0)), reviewer])).rows[0].due_at as Date
  if (!isTopupOrder(order)) await client.query("UPDATE subscriptions SET grace_ends_at=$2,revision=revision+1 WHERE id=$1 AND state='past_due' AND grace_ends_at<$2", [order.subscription_id, to])
  return { from, to }
}

/** When the invoice falls due now, and whether its deal already had the extra days. */
const dueOf = async (client: PoolClient, invoiceId: string) =>
  (await client.query(`SELECT ${invoiceDueSql('i')} AS due_at,${transferRejectedSql('i.id')} AS given FROM invoices i WHERE i.id=$1`, [invoiceId])).rows[0] as { due_at: Date; given: boolean }

/** Tells the customer once per rejection; the log step names the rejection. `invoice_id` is the invoice to pay now. */
const notifyRejected = (client: PoolClient, { step, order, invoice_id, reason }: { step: string; order: Record<string, any>; invoice_id: string; reason: TransferRejectionReason }) =>
  enqueueBillingNotice(client, `transfer_rejected:${step}`, { type: 'transfer_rejected', subscription_id: order.subscription_id, invoice_id, rejection_reason: reason })

/**
 * Finance found no transfer behind what the customer said. Only that word goes, so the invoice follows its own dates again and what waited for it goes
 * on; it gives no time to pay. A transfer sales recorded beside it stays to be reviewed.
 */
export async function dismissTransferClaim(pool: Pool, { invoice_id, reviewer, reason_code }: { invoice_id: string; reviewer: string; reason_code: TransferRejectionReason }): Promise<{ invoice_id: string }> {
  return transaction(pool, async client => {
    const { order, invoice } = await lockInvoice(client, invoice_id)
    if (invoice.status !== 'issued') throw new CommercialHttpError('invoice_not_payable', 409)
    const value_date = await clearCustomerClaim(client, invoice.id)
    if (!value_date) throw new CommercialHttpError('transfer_claim_missing', 409)
    const step = await recordStep(client, { step: 'transfer.claim_dismissed', actor: reviewer, customer_id: order.customer_id, subject: order.id, reason: reason_code,
      changes: { amount_minor: { from: null, to: Number(invoice.total_minor) }, value_date: { from: value_date, to: null } }, invoice_id: invoice.id })
    await notifyRejected(client, { step, order, invoice_id: invoice.id, reason: reason_code })
    return { invoice_id: invoice.id }
  })
}

function assertOtherReviewer(recorder: string, reviewer: string) {
  if (recorder === reviewer) throw new CommercialHttpError('transfer_self_review', 403)
}

/** The review of a transfer that already activated the account. */
async function reviewActivated(client: PoolClient, { invoice_id, reviewer, review, now = new Date() }: ReviewInput): Promise<TransferReviewResult> {
  const { order, invoice } = await lockInvoice(client, invoice_id)
  const attempt = (await client.query("SELECT *,value_date::text AS value_date FROM payment_attempts WHERE invoice_id=$1 AND review_state='pending' FOR UPDATE", [invoice.id])).rows[0]
  if (!attempt) throw new CommercialHttpError('transfer_not_pending_review', 409)
  assertOtherReviewer(attempt.recorded_by, reviewer)
  if (review.decision === 'reject') return rejectActivated(client, { order, invoice, attempt, reviewer, reason: review.reason_code, now })
  await client.query("UPDATE payment_attempts SET review_state='approved',reviewed_by=$2,reviewed_at=now(),updated_at=now() WHERE id=$1", [attempt.id, reviewer])
  await recordStep(client, { step: 'transfer.approved', actor: reviewer, customer_id: order.customer_id, subject: order.id, reason: 'confirmed',
    changes: { amount_minor: { from: null, to: Number(attempt.amount_minor) }, value_date: { from: null, to: attempt.value_date }, attempt_id: { from: null, to: attempt.id },
      review_state: { from: 'pending', to: 'approved' } }, invoice_id: invoice.id, receipt_id: attempt.receipt_id })
  return { invoice_id, decision: 'approve', replacement_invoice_id: null, due_at: null }
}

/**
 * The money never arrived. The order is reversed (final: no refund path accepts it), its invoice is credited in full with nothing to pay out,
 * and a replacement order and invoice ask for the same amount. The subscription is not touched: dunning makes it read-only if the replacement
 * is still unpaid when it falls due. An order not delivered yet ends undelivered and its purchase moves to the replacement; one whose delivery
 * is running, or may have reached the workspace, is decided when the delivery ends.
 */
async function rejectActivated(client: PoolClient, { order, invoice, attempt, reviewer, reason, now }: LockedInvoice & { attempt: Record<string, any>; reviewer: string; reason: TransferRejectionReason; now: Date }): Promise<TransferReviewResult> {
  await assertCustomerNotRetiring(client, order.customer_id)
  if (order.payment_state !== 'paid' || order.paid_attempt_id !== attempt.id || order.cancelled || invoice.status !== 'paid') throw new CommercialHttpError('order_not_reversible', 409)
  if ((await client.query("SELECT 1 FROM invoice_adjustments WHERE invoice_id=$1 AND status<>'void' AND cause<>'duplicate_payment'", [invoice.id])).rowCount) throw new CommercialHttpError('order_not_reversible', 409)
  const undelivered = order.fulfillment_state !== 'applied'
  if (undelivered) await closeUndelivered(client, order)

  await client.query("UPDATE payment_attempts SET status='canceled',review_state='rejected',reviewed_by=$2,reviewed_at=now(),review_reason=$3,updated_at=now() WHERE id=$1", [attempt.id, reviewer, reason])
  await client.query(`UPDATE orders SET payment_state='reversed',fulfillment_state=CASE WHEN $2 THEN 'failed' ELSE fulfillment_state END,cancelled=$2,
    fulfillment_retry_at=CASE WHEN $2 THEN NULL ELSE fulfillment_retry_at END WHERE id=$1`, [order.id, undelivered])
  await client.query("UPDATE invoices SET status='credit_pending' WHERE id=$1", [invoice.id])
  const creditNoteId = randomUUID()
  await client.query(`INSERT INTO invoice_adjustments(id,invoice_id,customer_id,kind,reason,amount_minor,currency,exponent,status,created_by,origin,cause)
    VALUES($1,$2,$3,'credit_note','Bank transfer rejected by finance; nothing was received',$4,$5,$6,'applied',$7,'system','transfer_rejected')`,
  [creditNoteId, invoice.id, invoice.customer_id, invoice.total_minor, invoice.currency, invoice.exponent, reviewer])
  await markTopupRefunded(client, order.id, reviewer, 'bank transfer rejected by finance')
  const step = await recordStep(client, { step: 'transfer.rejected', actor: reviewer, customer_id: order.customer_id, subject: order.id, reason,
    changes: { amount_minor: { from: null, to: Number(invoice.total_minor) }, attempt_id: { from: null, to: attempt.id }, review_state: { from: 'pending', to: 'rejected' },
      order_id: { from: null, to: order.id }, payment_state: { from: 'paid', to: 'reversed' }, invoice_status: { from: 'paid', to: 'credit_pending' }, credit_note_id: { from: null, to: creditNoteId } },
    invoice_id: invoice.id, receipt_id: attempt.receipt_id })
  const dueAt = await replacementDueAt(client, { order, invoice, now })
  const replacement = await issueReplacement(client, { order, dueAt })
  if (undelivered) await client.query("UPDATE commercial_branches SET order_id=$2 WHERE order_id=$1 AND state='pending'", [order.id, replacement.order_id])
  await recordStep(client, { step: 'invoice.replaced', actor: reviewer, customer_id: order.customer_id, subject: invoice.id, reason,
    changes: { replacement_order_id: { from: null, to: replacement.order_id! }, replacement_invoice_id: { from: null, to: replacement.id }, due_at: { from: null, to: replacement.due_at } }, invoice_id: invoice.id })
  await notifyRejected(client, { step, order, invoice_id: replacement.id, reason })
  return { invoice_id: invoice.id, decision: 'reject', replacement_invoice_id: replacement.id, due_at: replacement.due_at }
}

/** Three days from the rejection, or the trial end when that is later. One grace per deal: a replacement, or an invoice already given its time, keeps its due date. */
async function replacementDueAt(client: PoolClient, { order, invoice, now }: LockedInvoice & { now: Date }): Promise<Date> {
  const { given, due_at } = await dueOf(client, invoice.id)
  if (given) return due_at
  const trial = (await client.query('SELECT trial_ends_at FROM subscriptions WHERE id=$1', [order.subscription_id])).rows[0].trial_ends_at as Date | null
  return new Date(Math.max(now.getTime() + REJECTED_DUE_MS, trial?.getTime() ?? 0))
}

/** The same purchase again, unpaid: same charge, same target, a new order and a new invoice. A renewal's period moves to it; a first deal's is set again by the payment. */
async function issueReplacement(client: PoolClient, { order, dueAt }: { order: Record<string, any>; dueAt: Date }) {
  const charge = await storedCharge(client, order.charge_id)
  const next = (await client.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,charge_id,target_revision_id,expected_applied_revision_id,payment_state,fulfillment_state,
      effective_at,idempotency_key,request_digest,due_now_minor,currency,exponent,replaces_order_id)
    SELECT $2,customer_id,subscription_id,kind,charge_id,target_revision_id,expected_applied_revision_id,'awaiting_payment','not_started',
      effective_at,$3,request_digest,due_now_minor,currency,exponent,id FROM orders WHERE id=$1 RETURNING id,customer_id,subscription_id,kind`,
  [order.id, randomUUID(), `transfer-replacement:${order.id}`])).rows[0]
  const invoice = (await issueInvoiceFromCharge(client, { order: next, charge, dueAt }))!
  const period = (await client.query("UPDATE renewals SET status='superseded' WHERE order_id=$1 RETURNING subscription_id,period_start::text,period_end::text,kind", [order.id])).rows[0]
  if (period && order.kind === 'renewal') await client.query(`INSERT INTO renewals(id,subscription_id,period_start,period_end,kind,status,order_id,invoice_id) VALUES($1,$2,$3,$4,$5,'invoiced',$6,$7)`,
    [randomUUID(), period.subscription_id, period.period_start, period.period_end, period.kind, next.id, invoice.id])
  // What a return set aside waits for its money again. One already delivered keeps its days.
  if (order.fulfillment_state !== 'applied') await releasePeriodsOf(client, order.id)
  return invoice
}
