import type { Pool } from 'pg'
import { transferReviewViewSchema, type TransferReviewView } from '@liwan/commercial-contracts'
import { actorNames } from '../audit-feed.js'

/** The transfer sales recorded for each invoice: the one that paid it when there is one, otherwise the one waiting for finance. */
export async function transferReviews(pool: Pick<Pool, 'query'>, invoiceIds: string[]): Promise<Map<string, TransferReviewView>> {
  if (!invoiceIds.length) return new Map()
  const rows = (await pool.query(`SELECT DISTINCT ON (t.invoice_id) t.* FROM (
      SELECT a.invoice_id,a.review_state AS state,true AS activated,a.receipt_id,a.provider_ref AS reference,a.value_date::text AS value_date,a.recorded_by,
        a.reviewed_by,a.reviewed_at,a.review_reason AS reason_code,i.id AS replacement_invoice_id,a.created_at AS at
      FROM payment_attempts a LEFT JOIN orders o ON o.replaces_order_id=a.order_id AND a.review_state='rejected' LEFT JOIN invoices i ON i.order_id=o.id
      WHERE a.invoice_id=ANY($1::uuid[]) AND a.review_state IS NOT NULL
      UNION ALL SELECT k.invoice_id,'pending',false,k.receipt_id,k.recorded_reference,k.recorded_value_date::text,k.recorded_by,NULL,NULL,NULL,NULL,k.recorded_at
      FROM bank_transfer_claims k JOIN invoices i ON i.id=k.invoice_id WHERE k.invoice_id=ANY($1::uuid[]) AND k.receipt_id IS NOT NULL AND i.status='issued'
    ) t ORDER BY t.invoice_id,t.activated DESC,t.at DESC`, [invoiceIds])).rows
  const names = await actorNames(pool, rows.flatMap(row => [row.recorded_by, row.reviewed_by ?? '']))
  return new Map(rows.map(({ invoice_id, at: _at, ...row }) => [invoice_id as string, transferReviewViewSchema.parse({ ...row, reviewed_at: row.reviewed_at?.toISOString() ?? null,
    recorded_by_name: names.get(row.recorded_by) ?? null, reviewed_by_name: names.get(row.reviewed_by) ?? null })]))
}
