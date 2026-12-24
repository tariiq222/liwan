import { z } from 'zod'
import { InvoicePaidEventDataSchema } from './events'

// The machine pull of paid invoices: `GET /api/v1/integration/finance/paid-invoices`, scope `finance.paid_invoices.read`.
// Spec: docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md section 17.

export const PAID_INVOICE_PULL_PAGE = 200

const UtcTimestamp = z.iso.datetime()

/** Query of the keyset pull: rows with `(announced_at, data.invoice_id) > (updated_since, after_id)`. Values arrive as strings. */
export const PaidInvoicePullQuerySchema = z.object({
  updated_since: UtcTimestamp,
  after_id: z.coerce.number().int().min(0).default(0),
  limit: z.coerce.number().int().min(1).max(PAID_INVOICE_PULL_PAGE).default(100),
}).strict()

/** One announcement: written once, never changed. `data` is that of `finance.invoice.paid`. */
export const PaidInvoicePullItemSchema = z.object({
  announced_at: UtcTimestamp,
  data: InvoicePaidEventDataSchema,
}).strict()

export const PaidInvoicePullResponseSchema = z.object({
  items: z.array(PaidInvoicePullItemSchema),
  total: z.number().int().nonnegative(),
}).strict()

export type PaidInvoicePullQuery = z.infer<typeof PaidInvoicePullQuerySchema>
export type PaidInvoicePullItem = z.infer<typeof PaidInvoicePullItemSchema>
export type PaidInvoicePullResponse = z.infer<typeof PaidInvoicePullResponseSchema>
