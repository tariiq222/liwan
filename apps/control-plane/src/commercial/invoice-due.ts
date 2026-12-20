import type { PoolClient } from 'pg'
import { collectsFirstPeriodSql, inThisLifeSql } from './first-period.js'
import { CommercialHttpError } from './http-error.js'
import { topupInvoiceSql, topupOrderSql } from './topup-order.js'

/**
 * When an invoice falls due: the date on it, or the later one a rejected transfer gave its customer. Every reader of a due date uses this,
 * so the invoice, dunning, the attention list and the figures agree. `invoice` is the alias or name of the `invoices` row.
 */
export const invoiceDueSql = (invoice: string) => `COALESCE((SELECT x.due_at FROM invoice_due_extensions x WHERE x.invoice_id=${invoice}.id),${invoice}.due_at)`

/**
 * When an unpaid invoice stops its account: the grace of the billing settings after it falls due. An order left unpaid during a trial costs none of the trial, so its
 * grace counts from the trial's end. After a rejected transfer the due date is already the one grace the customer gets.
 */
export const invoiceGraceSql = (invoice: string, subscription: string) => `CASE WHEN ${transferRejectedSql(`${invoice}.id`)} THEN ${invoiceDueSql(invoice)}
  ELSE GREATEST(${invoiceDueSql(invoice)},${subscription}.trial_ends_at) + make_interval(hours => 24 * (SELECT grace_days FROM billing_settings WHERE singleton)) END`

/**
 * When dunning stops the account over this overdue invoice. A grace already running keeps its own end whatever the settings say since, but beside an invoice the
 * review holds it may be that one's, so the later of the two holds. After a rejected transfer only the invoice's own date counts.
 */
export const invoiceStopsSql = (invoice: string, subscription: string) => `CASE WHEN ${subscription}.grace_ends_at IS NULL OR ${transferRejectedSql(`${invoice}.id`)} THEN ${invoiceGraceSql(invoice, subscription)}
  WHEN EXISTS (SELECT 1 FROM invoices bh WHERE bh.subscription_id=${invoice}.subscription_id AND ${invoiceHeldSql('bh.id')} AND NOT ${topupInvoiceSql('bh.id')}) THEN GREATEST(${subscription}.grace_ends_at,${invoiceGraceSql(invoice, subscription)})
  ELSE ${subscription}.grace_ends_at END`

/** Whether a transfer sales recorded with its receipt still waits for finance beside this invoice. The customer's own unconfirmed claim does not count. */
export const claimUnderReviewSql = (invoiceId: string) => `EXISTS (SELECT 1 FROM bank_transfer_claims uk WHERE uk.invoice_id=${invoiceId} AND uk.receipt_id IS NOT NULL)`

/** Whether the money that paid this invoice is a recorded transfer finance has not decided yet. */
export const paymentUnderReviewSql = (invoiceId: string) => `EXISTS (SELECT 1 FROM payment_attempts ua WHERE ua.invoice_id=${invoiceId} AND ua.review_state='pending')`

/** Whether finance still has to decide a transfer sales recorded for this invoice, in either form. */
export const invoiceUnderReviewSql = (invoiceId: string) => `(${claimUnderReviewSql(invoiceId)} OR ${paymentUnderReviewSql(invoiceId)})`

/** Whether the customer says it transferred the money of the order. `orderId` is a SQL expression. */
export const transferClaimedSql = (orderId: string) => `EXISTS (SELECT 1 FROM bank_transfer_claims k JOIN invoices ci ON ci.id=k.invoice_id WHERE ci.order_id=${orderId} AND k.value_date IS NOT NULL)`
/** Refuses to void what the customer says it transferred: the money would arrive for a void invoice. The vendor records or dismisses the transfer first. The caller has locked the order and its invoice. */
export async function assertNotClaimed(client: Pick<PoolClient, 'query'>, orderIds: string[]) {
  if ((await client.query(`SELECT 1 FROM unnest($1::uuid[]) o(id) WHERE ${transferClaimedSql('o.id')} LIMIT 1`, [orderIds])).rowCount) throw new CommercialHttpError('transfer_claimed', 409)
}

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

/** Takes what the customer said off an invoice and returns the day it named, or undefined when it said nothing. What sales recorded stays. */
export async function clearCustomerClaim(client: Pick<PoolClient, 'query'>, invoiceId: string): Promise<string | undefined> {
  const said = (await client.query('SELECT value_date::text AS value_date FROM bank_transfer_claims WHERE invoice_id=$1 AND value_date IS NOT NULL', [invoiceId])).rows[0]
  await client.query('DELETE FROM bank_transfer_claims WHERE invoice_id=$1 AND receipt_id IS NULL', [invoiceId])
  await client.query('UPDATE bank_transfer_claims SET value_date=NULL,sender_reference=NULL,updated_at=now() WHERE invoice_id=$1', [invoiceId])
  return said?.value_date
}

/**
 * An invoice finance already rejected a transfer of: its customer had the extra days to pay, which are given once per deal. The mark outlives the rejected
 * recording. A first period keeps it through every invoice issued for it, whether more trial time, a change or a void took the earlier one back.
 */
export const transferRejectedSql = (invoiceId: string) => `EXISTS (SELECT 1 FROM invoices hi JOIN orders ho ON ho.id=hi.order_id
  WHERE (hi.id=${invoiceId} OR (${collectsFirstPeriodSql(`(SELECT hc.order_id FROM invoices hc WHERE hc.id=${invoiceId})`)}
      AND hi.id IN (SELECT he.invoice_id FROM renewals he JOIN invoices hc ON hc.subscription_id=he.subscription_id JOIN subscriptions hs ON hs.id=he.subscription_id
        WHERE hc.id=${invoiceId} AND he.status='superseded' AND ${inThisLifeSql('he.created_at', 'hs')})))
    AND (ho.replaces_order_id IS NOT NULL OR EXISTS (SELECT 1 FROM invoice_due_extensions hx WHERE hx.invoice_id=hi.id)))`

/** Whether the customer still has what the replaced order delivered. The replacement is then a debt: it is not cancelled, and paying it delivers nothing again. A rejected top-up gave its balance back. */
export const replacesHeldSql = (order: string) => `EXISTS (SELECT 1 FROM orders r WHERE r.id=${order}.replaces_order_id AND r.fulfillment_state='applied' AND NOT ${topupOrderSql(order)})`

/** Whether the subscription owes money for what it already used: only a payment, or the vendor ending the subscription, settles that. `subscriptionId` is a SQL expression. */
export const usedPeriodUnpaidSql = (subscriptionId: string) => `EXISTS (SELECT 1 FROM invoices ui JOIN orders uo ON uo.id=ui.order_id
  WHERE ui.subscription_id=${subscriptionId} AND ui.status='issued' AND ${replacesHeldSql('uo')})`
/** The refusal of everything that would wipe that debt. */
export const USED_PERIOD_UNPAID = 'used_period_unpaid'

/**
 * Whether the review stops this unpaid invoice's own calendar, the trial's end included when it is the first one. The customer counts as having
 * paid on time, so nothing that follows its dates acts until finance decides, but only for the first recording: after a rejection a new one is
 * reviewed while the date the rejection set stands.
 */
export const invoiceHeldSql = (invoiceId: string) => `(${claimUnderReviewSql(invoiceId)} AND EXISTS (SELECT 1 FROM invoices hs
  WHERE hs.id=${invoiceId} AND hs.status='issued' AND NOT ${transferRejectedSql(invoiceId)}))`

/** Whether the customer is late with this invoice at `at`: what dunning and the attention list act on. One the review holds is not late, and nobody owes an unpaid top-up. */
export const invoiceOverdueSql = (invoice: string, at: string) => `(${invoice}.status='issued' AND ${invoiceDueSql(invoice)} < ${at} AND NOT ${invoiceHeldSql(`${invoice}.id`)} AND NOT ${topupInvoiceSql(`${invoice}.id`)})`
