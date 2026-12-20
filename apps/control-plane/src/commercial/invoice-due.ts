import type { PoolClient } from 'pg'
import { CommercialHttpError } from './lifecycle.js'

/**
 * When an invoice falls due: the date on it, or the later one a rejected transfer gave its customer. Every reader of a due date uses this,
 * so the invoice, dunning, the attention list and the figures agree. `invoice` is the alias or name of the `invoices` row.
 */
export const invoiceDueSql = (invoice: string) => `COALESCE((SELECT x.due_at FROM invoice_due_extensions x WHERE x.invoice_id=${invoice}.id),${invoice}.due_at)`

/** Whether a transfer sales recorded with its receipt still waits for finance beside this invoice. The customer's own unconfirmed claim does not count. */
export const claimUnderReviewSql = (invoiceId: string) => `EXISTS (SELECT 1 FROM bank_transfer_claims uk WHERE uk.invoice_id=${invoiceId} AND uk.receipt_id IS NOT NULL)`

/** Whether the money that paid this invoice is a recorded transfer finance has not decided yet. */
export const paymentUnderReviewSql = (invoiceId: string) => `EXISTS (SELECT 1 FROM payment_attempts ua WHERE ua.invoice_id=${invoiceId} AND ua.review_state='pending')`

/** Whether finance still has to decide a transfer sales recorded for this invoice, in either form. */
export const invoiceUnderReviewSql = (invoiceId: string) => `(${claimUnderReviewSql(invoiceId)} OR ${paymentUnderReviewSql(invoiceId)})`

/**
 * The one guard of every path that voids, cancels, refunds, charges or pays an invoice: finance decides the recorded transfer first. The caller
 * already holds the subscription, the order or the invoice, which recording and reviewing a transfer take too, so the answer stays true until it
 * commits. A refund returns the money that paid the invoice, so only an unconfirmed `payment` stops it: a transfer waiting beside an invoice a
 * card already paid does not.
 */
export async function assertNotUnderReview(client: Pick<PoolClient, 'query'>, invoice: { invoice_id: string } | { order_id: string }, what: 'transfer' | 'payment' = 'transfer') {
  const [column, id] = 'invoice_id' in invoice ? ['id', invoice.invoice_id] : ['order_id', invoice.order_id]
  if ((await client.query(`SELECT 1 FROM invoices i WHERE i.${column}=$1 AND ${(what === 'payment' ? paymentUnderReviewSql : invoiceUnderReviewSql)('i.id')}`, [id])).rowCount) throw new CommercialHttpError('transfer_review_pending', 409)
}

/** Takes what sales recorded off an invoice once finance decided it. What the customer said itself stays. */
export async function clearRecordedClaim(client: Pick<PoolClient, 'query'>, invoiceId: string) {
  await client.query('DELETE FROM bank_transfer_claims WHERE invoice_id=$1 AND receipt_id IS NOT NULL AND value_date IS NULL', [invoiceId])
  await client.query(`UPDATE bank_transfer_claims SET receipt_id=NULL,recorded_by=NULL,recorded_reference=NULL,recorded_value_date=NULL,recorded_at=NULL,updated_at=now()
    WHERE invoice_id=$1 AND receipt_id IS NOT NULL`, [invoiceId])
}

/** An invoice finance already rejected a transfer of: its due date was given then. Both marks outlive the rejected recording. */
export const transferRejectedSql = (invoiceId: string) => `(EXISTS (SELECT 1 FROM invoice_due_extensions hx WHERE hx.invoice_id=${invoiceId})
  OR EXISTS (SELECT 1 FROM invoices hi JOIN orders ho ON ho.id=hi.order_id WHERE hi.id=${invoiceId} AND ho.replaces_order_id IS NOT NULL))`

/**
 * Whether what the replaced order bought during a trial is gone: the trial's end dropped it while its replacement was unpaid. `order` is the
 * alias or name of the replacement's row.
 */
export const droppedAtTrialEndSql = (order: string) => `EXISTS (SELECT 1 FROM orders dr JOIN free_base_locks dl ON dl.subscription_id=dr.subscription_id JOIN orders dlo ON dlo.id=dl.order_id
  WHERE dr.id=${order}.replaces_order_id AND dr.fulfillment_state='applied' AND dr.kind<>'renewal' AND dl.state IN ('ordered','done')
    AND dl.cause IN ('trial_end','first_invoice_unpaid') AND dlo.created_at>${order}.created_at)`

/** Whether the customer still has what the replaced order delivered. The replacement is then a debt: it is not cancelled, and paying it delivers nothing again. */
export const replacesHeldSql = (order: string) => `(EXISTS (SELECT 1 FROM orders r WHERE r.id=${order}.replaces_order_id AND r.fulfillment_state='applied') AND NOT ${droppedAtTrialEndSql(order)})`

/**
 * Whether the review stops this unpaid invoice's own calendar. The customer counts as having paid on time, so nothing that follows its dates acts
 * until finance decides, but only for the first recording: after a rejection a new one is reviewed while the date the rejection set stands,
 * unless the trial's end already dropped what it pays for.
 */
export const invoiceHeldSql = (invoiceId: string) => `(${claimUnderReviewSql(invoiceId)} AND EXISTS (SELECT 1 FROM invoices hs LEFT JOIN orders hd ON hd.id=hs.order_id
  WHERE hs.id=${invoiceId} AND hs.status='issued' AND (NOT ${transferRejectedSql(invoiceId)} OR ${droppedAtTrialEndSql('hd')})))`

/** Whether a held invoice keeps the subscription's trial from ending. */
export const trialHeldSql = (subscriptionId: string) => `EXISTS (SELECT 1 FROM invoices ri WHERE ri.subscription_id=${subscriptionId} AND ${invoiceHeldSql('ri.id')})`

export const trialHeld = async (client: Pick<PoolClient, 'query'>, subscriptionId: string) =>
  (await client.query(`SELECT ${trialHeldSql('$1')} AS held`, [subscriptionId])).rows[0].held as boolean
