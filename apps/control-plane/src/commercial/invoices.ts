import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { adjustmentSchema, customerCreditNoteSchema, invoiceSchema, TAX_LABELS, type Adjustment, type BankTransferClaim, type VoidBlock, type CustomerCreditNote, type CustomerInvoice, type SellerIdentity, type Invoice, type InvoiceExport, type Money, type Quote, type StuckRefund, type TransferReviewView } from '@liwan/commercial-contracts'
import { dateOnly } from './date-only.js'
import { billingSettings, sellerIdentityOf } from './billing-settings.js'
import { voidStateOf } from './invoice-void-rules.js'
import { stuckRefundViews } from './stuck-refund.js'
import { transferReviews } from './transfer-review-read.js'
import { refundEligibilityForInvoices, refundLockedInvoices, systemRefunds, type Refundability, type SystemRefund } from './settlements.js'

export type InvoiceView = Invoice
/** Vendor-console view: the customer-facing invoice plus the customer's name, whether the owner may still refund its
 * payment, and whether recording its pending refund drops the subscription to the free base (never sent to customers). */
/**
 * The refund the system makes through the payment provider for a vendor-requested note (with the last failure while it retries):
 * `in_progress` (nothing returned yet), `refunded_recording` (the provider returned the money and only the record is retried),
 * `provider_unverified` (a refund call was made and its outcome is not verified yet: the operator checks the provider's
 * dashboard and the worker keeps checking), `done`, or `failed` (given up, with the reason, and no money returned).
 * `stuck` is set only for the two states that hold a mark (`refunded_recording`, `provider_unverified`): what the operator needs to act.
 */
export type AutomaticRefund = { state: 'in_progress' | 'refunded_recording' | 'provider_unverified' | 'done' | 'failed'; reason: string | null; stuck: StuckRefund | null }
/** A credit note as the vendor console sees it: the server also says whether the operator may record its refund by hand (only with no automatic refund, or one that failed with no money returned). */
export type VendorAdjustment = Adjustment & { automatic_refund: AutomaticRefund | null; manual_record_allowed: boolean }
export type VendorInvoiceView = InvoiceView & { customer_name: string; adjustments: VendorAdjustment[]; bank_transfer_claim: BankTransferClaim | null; transfer_review: TransferReviewView | null; refund: Refundability & { locks_subscription: boolean }
  /** The void action of an unpaid renewal invoice: whether it can run now, and why not when it applies but is blocked (both false/null when it does not apply). */
  voidable: boolean; void_block: VoidBlock | null }
export type VendorInvoiceSummary = { outstanding: Money[] }
type Q = Pick<Pool, 'query'>

const d = (v: unknown): string => dateOnly(v as Date | string)
const ts = (v: unknown): string | null => (v == null ? null : v instanceof Date ? v.toISOString() : String(v))
const num = (v: unknown): number => Number(v)

export function invoiceView(row: any, lines: any[]): InvoiceView {
  const cur = row.currency as string
  const ex = num(row.exponent)
  const money = (minor: unknown) => ({ currency: cur, exponent: ex, minor: num(minor) })
  return invoiceSchema.parse({
    id: row.id, number: row.number ?? null, customer_id: row.customer_id, subscription_id: row.subscription_id,
    order_id: row.order_id ?? null, kind: row.kind, status: row.status, currency: cur,
    lines: [...lines].sort((a, b) => num(a.position) - num(b.position)).map(l => ({
      key: l.key, kind: l.kind, timing: l.timing, description: l.description, quantity: num(l.quantity),
      unit_amount: money(l.unit_minor), amount: money(l.amount_minor),
      period_start: d(l.period_start), period_end: d(l.period_end), source_revision_id: l.source_revision_id,
      ...(l.free_quantity == null ? {} : { free_quantity: num(l.free_quantity) }),
    })),
    subtotal: money(row.subtotal_minor), tax: money(row.tax_minor), total: money(row.total_minor),
    period_start: d(row.period_start), period_end: d(row.period_end),
    issued_at: ts(row.issued_at), due_at: ts(row.due_at), paid_at: ts(row.paid_at),
    // The invoice carries the label of the tax it actually charged: none when the policy that priced it charged none.
    tax_label: num(row.tax_minor) === 0 ? null : TAX_LABELS.vat_exclusive, official_tax_invoice: false,
  })
}

/** The claim as the wire shape: null while nobody has said they transferred. */
export const claimView = (row: Record<string, any> | undefined): BankTransferClaim | null => row
  ? { value_date: String(row.value_date).slice(0, 10), sender_reference: row.sender_reference ?? null, claimed_at: new Date(row.claimed_at).toISOString() } : null

const DEFAULT_DUE_DAYS = 7
/** Days between issuing an invoice and its due date: LIWAN_INVOICE_DUE_DAYS (0-90), default 7 (owner decision 2026-10-29). */
export function invoiceDueDays(env: Record<string, string | undefined> = process.env): number {
  const raw = env.LIWAN_INVOICE_DUE_DAYS
  if (raw === undefined || raw === '') return DEFAULT_DUE_DAYS
  const days = Number(raw)
  if (!Number.isInteger(days) || days < 0 || days > 90) throw new Error('invalid LIWAN_INVOICE_DUE_DAYS')
  return days
}

export async function issueInvoiceFromQuote(
  client: PoolClient,
  { order, quote, dueDays = invoiceDueDays(), dueAt }: { order: { id: string; customer_id: string; subscription_id: string; kind: string }; quote: Quote; dueDays?: number; dueAt?: Date },
): Promise<InvoiceView | null> {
  if (quote.due_now.minor === 0) return null
  const now = quote.lines.filter(l => l.timing === 'now')
  const subtotal = now.filter(l => l.kind !== 'tax').reduce((s, l) => s + l.amount.minor, 0)
  const tax = now.filter(l => l.kind === 'tax').reduce((s, l) => s + l.amount.minor, 0)
  const total = subtotal + tax
  if (total !== quote.due_now.minor) throw new Error('invoice_total_mismatch')
  const kind = order.kind === 'new' ? 'initial' : order.kind === 'renewal' ? 'renewal' : 'change'
  const periodStart = now[0]?.period_start ?? quote.effective_date
  const periodEnd = now[0]?.period_end ?? quote.next_renewal_at
  const id = randomUUID()
  const { currency, exponent } = quote.due_now
  const seller = sellerIdentityOf(await billingSettings(client))
  const ins = await client.query(
    `INSERT INTO invoices(id, customer_id, subscription_id, order_id, kind, status, currency, exponent,
       subtotal_minor, tax_minor, total_minor, period_start, period_end, due_at, seller)
     VALUES($1,$2,$3,$4,$5,'issued',$6,$7,$8,$9,$10,$11,$12, COALESCE($15::timestamptz, now() + make_interval(days => $13)), $14) RETURNING *`,
    // The seller identity is copied onto the invoice now: the settings row only holds the current one, and an issued invoice never changes.
    [id, order.customer_id, order.subscription_id, order.id, kind, currency, exponent, subtotal, tax, total, periodStart, periodEnd, dueDays,
      seller ? JSON.stringify(seller) : null, dueAt ?? null],
  )
  const lines: any[] = []
  for (let i = 0; i < now.length; i++) {
    const l = now[i]!
    const unit = l.quantity > 0 && l.amount.minor % l.quantity === 0 ? l.amount.minor / l.quantity : l.amount.minor
    const r = await client.query(
      `INSERT INTO invoice_lines(id, invoice_id, position, key, kind, timing, description, quantity, unit_minor, amount_minor,
         currency, exponent, period_start, period_end, source_revision_id, free_quantity)
       VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,NULL) RETURNING *`,
      [randomUUID(), id, i, l.key, l.kind, l.timing, l.description, l.quantity, unit, l.amount.minor,
        l.amount.currency, l.amount.exponent, l.period_start, l.period_end, l.source_revision_id],
    )
    lines.push(r.rows[0])
  }
  return invoiceView(ins.rows[0], lines)
}

/** One credit/debit note as the vendor console sees it, including the operator-recorded refund. */
export function adjustmentView(row: any): Adjustment {
  return adjustmentSchema.parse({
    id: row.id, invoice_id: row.invoice_id, customer_id: row.customer_id, kind: row.kind, reason: row.reason,
    amount: { currency: row.currency, exponent: num(row.exponent), minor: num(row.amount_minor) },
    status: row.status, origin: row.origin, created_at: ts(row.created_at), created_by: row.created_by,
    refund_reference: row.refund_reference ?? null, refunded_at: ts(row.refunded_at), refunded_by: row.refunded_by ?? null,
  })
}

async function hydrate(pool: Q, rows: any[]): Promise<InvoiceView[]> {
  if (!rows.length) return []
  const ids = rows.map(r => r.id)
  const ls = (await pool.query('SELECT * FROM invoice_lines WHERE invoice_id = ANY($1::uuid[])', [ids])).rows
  const due = new Map((await pool.query('SELECT invoice_id,due_at FROM invoice_due_extensions WHERE invoice_id = ANY($1::uuid[])', [ids])).rows.map(r => [r.invoice_id, r.due_at]))
  return rows.map(r => invoiceView({ ...r, due_at: due.get(r.id) ?? r.due_at }, ls.filter(l => l.invoice_id === r.id)))
}

type InvoiceFilter = { customer_id?: string; status?: string; limit?: number; offset?: number }

/** The one invoice query: filtered, newest first, paged in SQL. Rows carry the customer name for the vendor view only. */
async function selectInvoices(pool: Q, { customer_id, status, limit = 50, offset = 0 }: InvoiceFilter): Promise<{ rows: any[]; total: number }> {
  const where: string[] = []
  const args: unknown[] = []
  if (customer_id) { args.push(customer_id); where.push(`i.customer_id = $${args.length}`) }
  if (status) { args.push(status); where.push(`i.status = $${args.length}`) }
  const w = where.length ? `WHERE ${where.join(' AND ')}` : ''
  const total = num((await pool.query(`SELECT count(*)::int AS n FROM invoices i ${w}`, args)).rows[0].n)
  const rows = (await pool.query(
    `SELECT i.*, c.name AS customer_name FROM invoices i JOIN customers c ON c.id = i.customer_id ${w}
     ORDER BY i.created_at DESC, i.id LIMIT $${args.length + 1} OFFSET $${args.length + 2}`,
    [...args, limit, offset],
  )).rows
  return { rows, total }
}

/** A customer's own invoices; the customer name is never part of this view. */
export async function listInvoices(pool: Q, { customer_id, limit, offset }: { customer_id: string; limit?: number; offset?: number }): Promise<{ items: InvoiceView[]; total: number }> {
  const { rows, total } = await selectInvoices(pool, { customer_id, limit, offset })
  return { items: await hydrate(pool, rows), total }
}

export async function getInvoice(pool: Q, id: string, { customer_id }: { customer_id?: string } = {}): Promise<InvoiceView | null> {
  const args: unknown[] = [id]
  let w = 'id = $1'
  if (customer_id) { args.push(customer_id); w += ' AND customer_id = $2' }
  const rows = (await pool.query(`SELECT * FROM invoices WHERE ${w}`, args)).rows
  return (await hydrate(pool, rows))[0] ?? null
}

/** The audit event of an invoice export: the console posts the filters and the row count before it downloads, so the file leaves only with a record. */
export async function recordInvoiceExport(pool: Q, { actor, ...request }: InvoiceExport & { actor: string }): Promise<{ id: string }> {
  const id = randomUUID()
  await pool.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)', [id, actor, 'invoices.exported', 'invoices', 'Invoice list exported to CSV', JSON.stringify(request)])
  return { id }
}

/** A credit note as its own customer sees it: the typed cause stands in for the operator's free-text reason, and no operator name is carried. */
export function customerCreditNoteView(row: any): CustomerCreditNote {
  return customerCreditNoteSchema.parse({
    id: row.id, amount: { currency: row.currency, exponent: num(row.exponent), minor: num(row.amount_minor) }, cause: row.cause, status: row.status,
    created_at: ts(row.created_at), refunded_at: ts(row.refunded_at), refund_reference: row.refund_reference ?? null,
  })
}

/**
 * One invoice as its own customer reads and prints it (null for another customer's invoice, like getInvoice): the invoice,
 * the customer's legal name, the seller identity and the non-void credit notes. The seller is the copy taken when the
 * invoice was issued (`invoices.seller`); an invoice issued before that column existed, or while no legal name was set,
 * has none and shows the current identity.
 */
export async function getCustomerInvoice(pool: Q, id: string, { customer_id }: { customer_id?: string } = {}): Promise<CustomerInvoice | null> {
  const invoice = await getInvoice(pool, id, { customer_id })
  if (!invoice) return null
  const row = (await pool.query('SELECT i.seller, c.name AS customer_name FROM invoices i JOIN customers c ON c.id = i.customer_id WHERE i.id = $1', [id])).rows[0]
  const seller: SellerIdentity | null = row.seller ?? sellerIdentityOf(await billingSettings(pool))
  const notes = (await pool.query("SELECT * FROM invoice_adjustments WHERE invoice_id = $1 AND kind = 'credit_note' AND status <> 'void' ORDER BY created_at, id", [id])).rows
  return { ...invoice, customer_name: row.customer_name as string, seller, credit_notes: notes.map(customerCreditNoteView) }
}

function automaticRefundState({ status, provider_refund }: SystemRefund): AutomaticRefund['state'] {
  if (status !== 'pending') return status === 'done' ? 'done' : 'failed'
  return provider_refund === 'returned' ? 'refunded_recording' : provider_refund === 'attempted' ? 'provider_unverified' : 'in_progress'
}
function vendorAdjustmentView(row: any, outbox?: SystemRefund, stuck?: StuckRefund): VendorAdjustment {
  const automatic_refund = outbox ? { state: automaticRefundState(outbox), reason: outbox.error, stuck: stuck ?? null } : null
  return { ...adjustmentView(row), automatic_refund, manual_record_allowed: row.kind === 'credit_note' && row.status === 'pending' && (!automatic_refund || automatic_refund.state === 'failed') }
}

async function hydrateVendor(pool: Q, rows: any[]): Promise<VendorInvoiceView[]> {
  const views = await hydrate(pool, rows)
  const notes = rows.length ? (await pool.query('SELECT * FROM invoice_adjustments WHERE invoice_id = ANY($1::uuid[]) ORDER BY created_at,id', [rows.map(r => r.id)])).rows : []
  // One batched query for the page rather than three per invoice (B: performance).
  const eligibility = await refundEligibilityForInvoices(pool, rows.map(r => r.id))
  const locking = await refundLockedInvoices(pool, rows.map(r => r.id), ['refunded', 'pending'])
  const claims = rows.length ? (await pool.query('SELECT invoice_id,value_date::text AS value_date,sender_reference,claimed_at FROM bank_transfer_claims WHERE receipt_id IS NULL AND invoice_id = ANY($1::uuid[])', [rows.map(r => r.id)])).rows : []
  const reviews = await transferReviews(pool, rows.map(r => r.id))
  const automatic = await systemRefunds(pool, notes.map(n => n.id))
  const stuck = await stuckRefundViews(pool, notes, automatic)
  // Only an unpaid renewal invoice can offer the void; every other row skips the reads.
  const voids = await Promise.all(rows.map(r => r.kind === 'renewal' && r.status === 'issued' ? voidStateOf(pool, r.id) : { voidable: false, void_block: null }))
  return views.map((v, i) => ({ ...v, ...voids[i]!, customer_name: rows[i].customer_name as string, bank_transfer_claim: claimView(claims.find(c => c.invoice_id === v.id)), transfer_review: reviews.get(v.id) ?? null, adjustments: notes.filter(n => n.invoice_id === v.id).map(n => vendorAdjustmentView(n, automatic.get(n.id), stuck.get(n.id))),
    refund: { ...(eligibility.get(rows[i].id) ?? { refundable: false, first_payment: false, until: null, window_days: 0 }), locks_subscription: locking.has(rows[i].id) } }))
}

export async function getVendorInvoice(pool: Q, id: string): Promise<VendorInvoiceView | null> {
  const rows = (await pool.query('SELECT i.*, c.name AS customer_name FROM invoices i JOIN customers c ON c.id = i.customer_id WHERE i.id = $1', [id])).rows
  return (await hydrateVendor(pool, rows))[0] ?? null
}

/** Vendor list: a filtered page plus the outstanding balance (issued invoices) for the same customer scope, ignoring the status filter. */
export async function listVendorInvoices(
  pool: Q,
  filter: InvoiceFilter = {},
): Promise<{ items: VendorInvoiceView[]; total: number; summary: VendorInvoiceSummary }> {
  const { rows, total } = await selectInvoices(pool, filter)
  const args = filter.customer_id ? [filter.customer_id] : []
  const sums = (await pool.query(
    `SELECT currency, exponent, sum(total_minor)::bigint AS minor FROM invoices WHERE status = 'issued'${args.length ? ' AND customer_id = $1' : ''}
     GROUP BY currency, exponent ORDER BY currency`,
    args,
  )).rows
  return {
    items: await hydrateVendor(pool, rows), total,
    summary: { outstanding: sums.map(r => ({ currency: r.currency, exponent: num(r.exponent), minor: num(r.minor) })) },
  }
}
