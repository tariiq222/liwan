import { collectsFirstPeriodSql, FIRST_INVOICE_VOID_DAYS, neverPaidTrialSql } from './first-period.js'
import { LIVE_ATTEMPT_STATUSES } from './form-payments.js'
import { invoiceDueSql, invoiceUnderReviewSql, usedPeriodUnpaidSql } from './invoice-due.js'
import { tenantRetiringSql } from './tenant-deletion-read.js'

/**
 * The unpaid first invoice that ends a read-only subscription, as `id` and the moment (`void_at`) that happens; no row when nothing would end it as
 * things stand. The end voids every issued invoice, so money that may still come for any of them stops it. The one rule of the run that ends it and
 * of the day the subscription view names. `s` is the alias of the subscription's row.
 */
export const firstInvoiceVoidSql = (s: string) => `SELECT i.id,${invoiceDueSql('i')} + interval '${FIRST_INVOICE_VOID_DAYS} days' AS void_at FROM invoices i
  WHERE i.subscription_id=${s}.id AND i.status='issued' AND ${s}.state='suspended' AND NOT ${s}.manual_suspension AND ${neverPaidTrialSql(s)} AND ${collectsFirstPeriodSql('i.order_id')}
    AND NOT ${tenantRetiringSql(`${s}.customer_id`)} AND NOT ${usedPeriodUnpaidSql(`${s}.id`)}
    AND NOT EXISTS (SELECT 1 FROM invoices w WHERE w.subscription_id=${s}.id AND (${invoiceUnderReviewSql('w.id')} OR w.status='issued' AND (
      EXISTS (SELECT 1 FROM bank_transfer_claims k WHERE k.invoice_id=w.id)
      OR EXISTS (SELECT 1 FROM payment_attempts a WHERE a.order_id=w.order_id AND a.status IN (${LIVE_ATTEMPT_STATUSES.map(status => `'${status}'`).join(',')})))))`
