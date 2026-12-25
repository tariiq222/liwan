import type { Pool, PoolClient } from 'pg'
import { z } from 'zod'
import { transaction } from '../db.js'
import { invoicePaidSchema, type InvoicePaid } from '../events/catalogue.js'
import { utcTimestampSchema } from '../events/envelope.js'
import type { SourceClient } from './client.js'
import { recordPaidInvoice, resolveHeldCredits } from './credits.js'
import { openIssue } from './issues.js'
import { packOf, type BillingSourceContext, type Queryable } from './mapping.js'
import { runFeedPass, type PassControl, type PullResult } from './pull.js'

// A paid invoice reaches this source twice: as the event `finance.invoice.paid` and in the pull of the announcements (contract section 17).
// Both end in `applyPaidInvoice`, which credits its packs exactly once and never before the operator's cutoff. Only the event also tries the
// customer's refused credits again (`applyPaidInvoiceEvent`).

/** `announced_at` precedes the commit of its transaction, so a late one can land below the cursor: each pass reads this much again. */
const OVERLAP_MS = 24 * 3_600_000

/** One announcement, as the instance serves it. */
const announcementSchema = z.strictObject({ announced_at: utcTimestampSchema, data: invoicePaidSchema })
const positionSchema = z.object({ announced_at: utcTimestampSchema, data: z.object({ invoice_id: z.int().positive() }) })

/** `invoicesFrom` is the operator's cutoff (`requireInvoiceCutoff`). */
export type PaidInvoiceContext = BillingSourceContext & { invoicesFrom: Date }

type LedgerRow = { line_no: number; customer_ref: string | null; product_code: string; quantity: string }
type Difference = 'line_missing' | 'customer_ref' | 'product_code' | 'quantity'

/** How a ledger row differs from the line now at its position. Both quantities come from the same JSON number, so equal ones compare equal. */
function difference(row: LedgerRow, invoice: InvoicePaid): Difference | undefined {
  const line = invoice.lines[row.line_no]
  if (!line) return 'line_missing'
  if (row.customer_ref !== invoice.customer_external_ref) return 'customer_ref'
  if (row.product_code !== line.product_code) return 'product_code'
  return Number(row.quantity) === line.quantity ? undefined : 'quantity'
}

const ledgerRows = async (client: Queryable, invoiceId: number): Promise<LedgerRow[]> =>
  (await client.query(`SELECT line_no,customer_ref,product_code,quantity::text AS quantity FROM billing_source_pack_credits
    WHERE invoice_id=$1 ORDER BY line_no`, [invoiceId])).rows

/**
 * Applies one paid invoice in the caller's transaction. `paid.at` is the instant of the path it came by: the event's `occurred_at` or the
 * announcement's `announced_at`. Before the cutoff nothing is written. An invoice whose content differs from the ledger rows it already has
 * changes nothing and opens `invoice_conflict`. Only a line that belongs in the ledger and has no row is recorded; an invoice without one (a
 * repeated delivery, or no pack line at all) takes no further lock. The pull reads a day again on every pass, so most of what it brings ends
 * there. The advisory lock on the invoice id, taken before any other lock of this writer, keeps an event and a pull of the same invoice from
 * passing the comparison together.
 */
export async function applyPaidInvoice(client: PoolClient, paid: { at: string; invoice: InvoicePaid }, ctx: PaidInvoiceContext): Promise<'recorded' | 'nothing_to_record' | 'before_cutoff' | 'conflict'> {
  if (Date.parse(paid.at) < ctx.invoicesFrom.getTime()) return 'before_cutoff'
  const { invoice } = paid
  await client.query("SELECT pg_advisory_xact_lock(hashtextextended('billing-source-invoice:' || $1::text, 0))", [invoice.invoice_id])
  const rows = await ledgerRows(client, invoice.invoice_id)
  const [cause, ...others] = rows.map(row => difference(row, invoice)).filter(found => found !== undefined)
  if (cause) {
    await openIssue(client, { kind: 'invoice_conflict', subject: `invoice:${invoice.invoice_id}`, detail: { cause, count: others.length + 1 } })
    return 'conflict'
  }
  const recorded = new Set(rows.map(row => row.line_no))
  const missing = invoice.lines.some((line, position) => !recorded.has(position) && line.product_code !== null && packOf(ctx.mapping, line.product_code) !== 'other')
  if (!missing) return 'nothing_to_record'
  // A line that has its row is passed without its code: the positions stay, and a credited code that has left the mapping is not reported as unmapped.
  const lines = invoice.lines.map((line, position) => recorded.has(position) ? { ...line, product_code: null } : line)
  await recordPaidInvoice(client, { ...invoice, lines }, ctx)
  return 'recorded'
}

/**
 * Applies the invoice of a paid event. The evaluate pass does not select a customer whose only open rows are `refused`, so an event with
 * nothing to record tries them again; one that records a line has done so already. The subscriptions are locked only when such a row exists.
 */
export async function applyPaidInvoiceEvent(client: PoolClient, paid: { at: string; invoice: InvoicePaid }, ctx: PaidInvoiceContext): Promise<void> {
  if (await applyPaidInvoice(client, paid, ctx) !== 'nothing_to_record') return
  const customerRef = paid.invoice.customer_external_ref
  if (customerRef === null) return
  const refused = await client.query("SELECT 1 FROM billing_source_pack_credits WHERE customer_ref=$1 AND state='refused' LIMIT 1", [customerRef])
  if (refused.rowCount) await resolveHeldCredits(client, customerRef, ctx)
}

type InvoicesPassDeps = PassControl & { client: SourceClient; ctx: PaidInvoiceContext }

/** One pass over the announcements of paid invoices, each applied in its own transaction. */
export const runInvoicesPullPass = (pool: Pool, deps: InvoicesPassDeps): Promise<PullResult> => runFeedPass(pool, {
  feed: 'invoices',
  walkStart: async cursor => {
    const cutoff = deps.ctx.invoicesFrom.getTime()
    return new Date(cursor ? Math.max(cutoff, Date.parse(cursor) - OVERLAP_MS) : cutoff).toISOString()
  },
  pullPage: query => deps.client.pullPaidInvoices(query),
  position: raw => {
    const parsed = positionSchema.safeParse(raw)
    return parsed.success ? { at: parsed.data.announced_at, id: parsed.data.data.invoice_id } : undefined
  },
  apply: async raw => {
    const parsed = announcementSchema.safeParse(raw)
    if (!parsed.success) return 'invalid'
    const { announced_at: at, data: invoice } = parsed.data
    return await transaction(pool, client => applyPaidInvoice(client, { at, invoice }, deps.ctx)) === 'recorded' ? 'stored' : 'unchanged'
  },
}, deps)
