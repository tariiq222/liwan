import { z } from 'zod'

const day = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)

/** The only files a payment receipt may be. The declared type must match the file's leading bytes; the file is stored and downloaded, never opened by the server. */
export const RECEIPT_MEDIA_TYPES = ['application/pdf', 'image/jpeg', 'image/png'] as const
export const receiptMediaTypeSchema = z.enum(RECEIPT_MEDIA_TYPES)
export type ReceiptMediaType = z.infer<typeof receiptMediaTypeSchema>
/** The largest receipt, in bytes (5 MB). */
export const RECEIPT_MAX_BYTES = 5 * 1024 * 1024

/** A stored receipt without its bytes. `content_deleted_at` is set when the customer's deletion removed the file; the digest stays. */
export const paymentReceiptSchema = z.strictObject({
  id: z.uuid(), customer_id: z.uuid(), invoice_id: z.uuid(), media_type: receiptMediaTypeSchema,
  size_bytes: z.number().int().min(1).max(RECEIPT_MAX_BYTES), sha256: z.string().regex(/^[a-f0-9]{64}$/),
  uploaded_by: z.string().min(1), created_at: z.iso.datetime(), content_deleted_at: z.iso.datetime().nullable(),
})
export type PaymentReceipt = z.infer<typeof paymentReceiptSchema>

/** When a transfer recorded by sales activates the account: at once, with finance reviewing afterwards, or only once finance confirms it. */
export const transferActivationSchema = z.enum(['on_record', 'on_finance_confirm'])
export type TransferActivation = z.infer<typeof transferActivationSchema>

/** POST /v1/commercial/invoices/{id}/recorded-transfer: the receipt is mandatory and the amount is the invoice total. */
export const recordedTransferRequestSchema = z.strictObject({
  receipt_id: z.uuid(), reference: z.string().trim().min(3).max(200), amount: z.number().int().positive(), value_date: day,
})
export type RecordedTransferRequest = z.infer<typeof recordedTransferRequestSchema>
/** `replay`: this transfer was already recorded on this invoice and nothing was written. */
export const recordedTransferResultSchema = z.strictObject({
  invoice_id: z.uuid(), order_id: z.uuid(), state: z.enum(['activated', 'awaiting_review']), replay: z.boolean(),
})
export type RecordedTransferResult = z.infer<typeof recordedTransferResultSchema>

export const transferRejectionReasonSchema = z.enum(['not_received', 'amount_mismatch', 'receipt_invalid', 'wrong_account', 'duplicate'])
export type TransferRejectionReason = z.infer<typeof transferRejectionReasonSchema>
/** POST /v1/commercial/invoices/{id}/transfer-review: finance approves the recorded transfer, or rejects it with a reason code. */
export const transferReviewRequestSchema = z.discriminatedUnion('decision', [
  z.strictObject({ decision: z.literal('approve') }),
  z.strictObject({ decision: z.literal('reject'), reason_code: transferRejectionReasonSchema }),
])
export type TransferReviewRequest = z.infer<typeof transferReviewRequestSchema>
/** The replacement invoice and its due date exist only when a transfer that had activated the account was rejected. */
export const transferReviewResultSchema = z.strictObject({
  invoice_id: z.uuid(), decision: z.enum(['approve', 'reject']),
  replacement_invoice_id: z.uuid().nullable(), due_at: z.iso.datetime().nullable(),
})
export type TransferReviewResult = z.infer<typeof transferReviewResultSchema>
/** POST /v1/commercial/invoices/{id}/transfer-claim/dismiss: finance found no transfer behind what the customer said it sent. The answer names the invoice. */
export const dismissTransferClaimRequestSchema = z.strictObject({ reason_code: transferRejectionReasonSchema })
export type DismissTransferClaimRequest = z.infer<typeof dismissTransferClaimRequestSchema>

/** The sales-recorded transfer of one invoice as the vendor invoice view shows it (`transfer_review`, null when sales recorded none). */
export const transferReviewViewSchema = z.strictObject({
  state: z.enum(['pending', 'approved', 'rejected']),
  /** Whether the transfer paid the invoice when it was recorded; false while it waits for finance under `on_finance_confirm`. */
  activated: z.boolean(),
  receipt_id: z.uuid(), reference: z.string(), value_date: day,
  recorded_by: z.string(), recorded_by_name: z.string().nullable(),
  reviewed_by: z.string().nullable(), reviewed_by_name: z.string().nullable(), reviewed_at: z.iso.datetime().nullable(),
  reason_code: transferRejectionReasonSchema.nullable(), replacement_invoice_id: z.uuid().nullable(),
})
export type TransferReviewView = z.infer<typeof transferReviewViewSchema>
