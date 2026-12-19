import type { PoolClient } from 'pg'

/**
 * When an invoice falls due: the date on it, or the later one a rejected transfer gave its customer. Every reader of a due date uses this,
 * so the invoice, dunning, the attention list and the figures agree. `invoice` is the alias or name of the `invoices` row.
 */
export const invoiceDueSql = (invoice: string) => `COALESCE((SELECT x.due_at FROM invoice_due_extensions x WHERE x.invoice_id=${invoice}.id),${invoice}.due_at)`

/** Whether a transfer sales recorded with its receipt waits for finance on this issued invoice. The customer's own unconfirmed claim does not count. */
export const invoiceUnderReviewSql = (invoiceId: string) => `EXISTS (SELECT 1 FROM bank_transfer_claims uk JOIN invoices ui ON ui.id=uk.invoice_id
  WHERE uk.invoice_id=${invoiceId} AND uk.receipt_id IS NOT NULL AND ui.status='issued')`

/**
 * The same for any invoice of a subscription. The customer counts as having paid on time, so until finance decides nothing that follows the
 * calendar (the trial end, dunning, their notices) acts on the subscription.
 */
export const transferUnderReviewSql = (subscriptionId: string) => `EXISTS (SELECT 1 FROM invoices ri WHERE ri.subscription_id=${subscriptionId} AND ${invoiceUnderReviewSql('ri.id')})`

export const transferUnderReview = async (client: Pick<PoolClient, 'query'>, subscriptionId: string) =>
  (await client.query(`SELECT ${transferUnderReviewSql('$1')} AS waiting`, [subscriptionId])).rows[0].waiting as boolean
