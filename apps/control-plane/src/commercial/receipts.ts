import { createHash, randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { paymentReceiptSchema, RECEIPT_MAX_BYTES, receiptMediaTypeSchema, type PaymentReceipt, type ReceiptMediaType } from '@liwan/commercial-contracts'
import { transaction } from '../db.js'
import { CommercialHttpError } from './http-error.js'
import { recordStep } from './process-log.js'
import { assertCustomerNotRetiring } from './tenant-deletion-read.js'

/** The leading bytes every file of the type starts with. The file is checked against them and never parsed. */
const LEADING_BYTES: Record<ReceiptMediaType, Buffer> = {
  'application/pdf': Buffer.from('%PDF-', 'latin1'),
  'image/jpeg': Buffer.from([0xff, 0xd8, 0xff]),
  'image/png': Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
}
const EXTENSIONS: Record<ReceiptMediaType, string> = { 'application/pdf': 'pdf', 'image/jpeg': 'jpg', 'image/png': 'png' }
const COLUMNS = 'id,customer_id,invoice_id,media_type,size_bytes,sha256,uploaded_by,created_at,content_deleted_at'

const receiptView = (row: Record<string, any>): PaymentReceipt => paymentReceiptSchema.parse({ ...row,
  created_at: row.created_at.toISOString(), content_deleted_at: row.content_deleted_at?.toISOString() ?? null })

/** Stores one receipt for an invoice. The same file sent twice for the same invoice is the same receipt (`replay`). */
export async function uploadReceipt(pool: Pool, input: { invoice_id: string; content: Buffer; media_type: string | undefined; actor: string }): Promise<{ receipt: PaymentReceipt; replay: boolean }> {
  const { content } = input
  const type = receiptMediaTypeSchema.safeParse(input.media_type?.split(';')[0]!.trim().toLowerCase())
  if (!type.success) throw new CommercialHttpError('receipt_type_unsupported', 422, 'media_type')
  if (content.length > RECEIPT_MAX_BYTES) throw new CommercialHttpError('too_large', 413)
  const leading = LEADING_BYTES[type.data]
  if (!content.subarray(0, leading.length).equals(leading)) throw new CommercialHttpError('receipt_content_mismatch', 422, 'content')
  const sha256 = createHash('sha256').update(content).digest('hex')
  return transaction(pool, async client => {
    // The customer before the invoice, the order every payment writer takes them: the new row refers to both.
    await client.query('SELECT 1 FROM customers WHERE id=(SELECT customer_id FROM invoices WHERE id=$1) FOR KEY SHARE', [input.invoice_id])
    const invoice = (await client.query('SELECT id,customer_id,status FROM invoices WHERE id=$1 FOR SHARE', [input.invoice_id])).rows[0]
    if (!invoice) throw new CommercialHttpError('not_found', 404)
    if (!['issued', 'paid'].includes(invoice.status)) throw new CommercialHttpError('invoice_not_payable', 409)
    await assertCustomerNotRetiring(client, invoice.customer_id)
    const row = (await client.query(`INSERT INTO payment_receipts(id,customer_id,invoice_id,content,media_type,size_bytes,sha256,uploaded_by)
      VALUES($1,$2,$3,$4,$5,$6,$7,$8) ON CONFLICT (invoice_id,sha256) DO NOTHING RETURNING ${COLUMNS}`,
    [randomUUID(), invoice.customer_id, invoice.id, content, type.data, content.length, sha256, input.actor])).rows[0]
    if (!row) return { receipt: receiptView((await client.query(`SELECT ${COLUMNS} FROM payment_receipts WHERE invoice_id=$1 AND sha256=$2`, [invoice.id, sha256])).rows[0]), replay: true }
    await recordStep(client, { step: 'receipt.uploaded', actor: input.actor, customer_id: invoice.customer_id, subject: invoice.id, reason: 'recorded',
      changes: { size_bytes: { from: null, to: content.length } }, invoice_id: invoice.id, receipt_id: row.id })
    return { receipt: receiptView(row), replay: false }
  })
}

export type ReceiptFile = { content: Buffer; media_type: ReceiptMediaType; filename: string }
/** The stored file, for a download only. */
export async function receiptFile(pool: Pick<Pool, 'query'>, id: string): Promise<ReceiptFile> {
  const row = (await pool.query('SELECT id,media_type,content FROM payment_receipts WHERE id=$1', [id])).rows[0]
  if (!row) throw new CommercialHttpError('not_found', 404)
  if (!row.content) throw new CommercialHttpError('receipt_content_deleted', 410)
  const media_type = receiptMediaTypeSchema.parse(row.media_type)
  return { content: row.content, media_type, filename: `receipt-${row.id}.${EXTENSIONS[media_type]}` }
}

/**
 * The receipt can prove a transfer of this invoice: it was uploaded for it, its file is still there, and the same file proves no other
 * invoice's live transfer. The lock on the digest makes two recordings of one file, for two invoices, see each other.
 */
export async function assertReceiptUsable(client: PoolClient, input: { receipt_id: string; invoice_id: string }) {
  const receipt = (await client.query('SELECT sha256 FROM payment_receipts WHERE id=$1 AND invoice_id=$2 AND content IS NOT NULL', [input.receipt_id, input.invoice_id])).rows[0]
  if (!receipt) throw new CommercialHttpError('receipt_not_found', 422, 'receipt_id')
  await client.query('SELECT pg_advisory_xact_lock(hashtextextended($1,0))', [`payment-receipt:${receipt.sha256}`])
  const used = await client.query(`SELECT 1 FROM payment_receipts r WHERE r.sha256=$1 AND r.invoice_id<>$2
    AND (EXISTS (SELECT 1 FROM payment_attempts a WHERE a.receipt_id=r.id AND a.review_state<>'rejected')
      OR EXISTS (SELECT 1 FROM bank_transfer_claims k WHERE k.receipt_id=r.id))`, [receipt.sha256, input.invoice_id])
  if (used.rowCount) throw new CommercialHttpError('receipt_in_use', 409, 'receipt_id')
}
