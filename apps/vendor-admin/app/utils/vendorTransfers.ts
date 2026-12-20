import { RECEIPT_MAX_BYTES, RECEIPT_MEDIA_TYPES, transferRejectionReasonSchema, type RecordedTransferResult, type TransferReviewView } from '@liwan/commercial-contracts'

// ---- The receipt file the vendor attaches to a recorded transfer ----
/** The `accept` list of the file picker: the same three types the control plane stores. */
export const RECEIPT_ACCEPT = RECEIPT_MEDIA_TYPES.join(',')
export type ReceiptProblem = 'empty' | 'type' | 'size'

/** What is wrong with a chosen file before anything is sent; the control plane judges the bytes again. */
export function receiptProblem(file: { type: string; size: number }): ReceiptProblem | null {
  if (!(RECEIPT_MEDIA_TYPES as readonly string[]).includes(file.type)) return 'type'
  if (file.size < 1) return 'empty'
  return file.size > RECEIPT_MAX_BYTES ? 'size' : null
}

/** "1.4 MB", "820 KB": the size as a person reads it (binary kilobytes, one decimal from a megabyte up). */
export function formatFileSize(bytes: number, locale: string): string {
  const number = (value: number, digits: number) => new Intl.NumberFormat(locale, { maximumFractionDigits: digits }).format(value)
  if (bytes < 1024 * 1024) return `${number(Math.max(1, Math.round(bytes / 1024)), 0)} KB`
  return `${number(bytes / (1024 * 1024), 1)} MB`
}

/** The download link of a stored receipt (the proxy answers it as an attachment, never inline). */
export const receiptDownloadPath = (id: string) => `/api/vendor/v1/commercial/receipts/${encodeURIComponent(id)}`

// ---- Finance review of a recorded transfer ----
export const REJECTION_REASONS = transferRejectionReasonSchema.options
/** `hidden`: nothing to decide; `available`: finance may decide; `self`: finance holds the grant but recorded this transfer itself, and the server refuses it. */
export type TransferReviewState = { kind: 'hidden' } | { kind: 'available' } | { kind: 'self' }

/** The `recorded_by` the control plane stores for an account. */
export const accountActor = (id: number | null | undefined) => (id == null ? null : `account:${id}`)

export function transferReviewState(view: Pick<TransferReviewView, 'state' | 'recorded_by'> | null | undefined, input: { canReview: boolean; accountId: number | null | undefined }): TransferReviewState {
  if (!view || view.state !== 'pending' || !input.canReview) return { kind: 'hidden' }
  return view.recorded_by === accountActor(input.accountId) ? { kind: 'self' } : { kind: 'available' }
}

/** What the vendor is told right after recording: the account is active, or it waits for finance. */
export const recordedTransferOutcomeKey = (state: RecordedTransferResult['state']) => `vendor.invoices.recordedTransfer.outcome.${state}`
