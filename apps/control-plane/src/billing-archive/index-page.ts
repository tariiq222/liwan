// The human-readable pages of an archive: index.txt and index.html (one row per invoice, then each invoice with its lines
// and its credit and debit notes) and README.txt (how to read and verify the archive without Liwan). Built from the data
// files alone, so the same data gives the same pages byte for byte.
import { compareText } from './canonical.js'
import { readRows } from './manifest.js'

type Row = Record<string, any>
type Block = { number: string; title: string; summary: [string, string][]; lines: string[][]; notes: string[][] }
const SUMMARY_HEADERS = ['Number', 'Issued (Riyadh)', 'Customer', 'Kind', 'Status', 'Due (effective)', 'Paid (Riyadh)', 'Total', 'Credit notes', 'Seller source']
const LINE_HEADERS = ['#', 'Key', 'Timing', 'Description', 'Quantity', 'Unit', 'Amount']
const NOTE_HEADERS = ['Id', 'Kind', 'Cause', 'Status', 'Amount', 'Created (Riyadh)', 'Refund reference']

/** Minor units as a decimal with the exponent's digits: 11500 with exponent 2 is "115.00 SAR". */
function formatMoney(minor: string, exponent: number, currency: string): string {
  const value = BigInt(minor)
  const abs = value < 0n ? -value : value
  const scale = 10n ** BigInt(exponent)
  const whole = abs / scale
  const fraction = exponent ? `.${String(abs % scale).padStart(exponent, '0')}` : ''
  return `${value < 0n ? '-' : ''}${whole}${fraction} ${currency}`
}

/** Asia/Riyadh is UTC+03:00 all year (no daylight saving); the archive stores UTC. */
function riyadh(timestamp: string | null): string {
  if (!timestamp) return ''
  const moved = new Date(Date.parse(`${timestamp.slice(0, 19)}Z`) + 3 * 3600_000)
  return moved.toISOString().slice(0, 16).replace('T', ' ')
}

export async function buildBlocks(dir: string): Promise<Block[]> {
  const customers = new Map<string, string>()
  for await (const row of readRows(dir, 'customers')) customers.set(row.id, row.name)
  const extensions = new Map<string, string>()
  for await (const row of readRows(dir, 'invoice_due_extensions')) extensions.set(row.invoice_id, row.due_at)
  const lines = new Map<string, Row[]>()
  for await (const row of readRows(dir, 'invoice_lines')) lines.set(row.invoice_id, [...(lines.get(row.invoice_id) ?? []), row])
  const notes = new Map<string, Row[]>()
  for await (const row of readRows(dir, 'invoice_adjustments')) notes.set(row.invoice_id, [...(notes.get(row.invoice_id) ?? []), row])
  const invoices: Row[] = []
  for await (const row of readRows(dir, 'invoices')) invoices.push(row)
  invoices.sort((a, b) => compareText(`${a.number ?? '\uffff'}\u0000${a.id}`, `${b.number ?? '\uffff'}\u0000${b.id}`))

  return invoices.map(invoice => {
    const own = notes.get(invoice.id) ?? []
    const money = (minor: string) => formatMoney(minor, Number(invoice.exponent), invoice.currency)
    const credited = own.filter(n => n.kind === 'credit_note' && n.status !== 'void').reduce((sum, n) => sum + BigInt(n.amount_minor), 0n)
    const label = invoice.number ?? `(no number) ${invoice.id}`
    return {
      number: label, title: `${label} ${invoice.id}`,
      summary: [['Number', label], ['Issued (Riyadh)', riyadh(invoice.issued_at)], ['Customer', customers.get(invoice.customer_id) ?? invoice.customer_id], ['Kind', invoice.kind],
        ['Status', invoice.status], ['Due (effective)', riyadh(extensions.get(invoice.id) ?? invoice.due_at)], ['Paid (Riyadh)', riyadh(invoice.paid_at)],
        ['Total', money(invoice.total_minor)], ['Credit notes', money(String(credited))], ['Seller source', invoice.seller_source]],
      lines: (lines.get(invoice.id) ?? []).sort((a, b) => a.position - b.position).map(l => [String(l.position), l.key, l.timing, l.description, String(l.quantity), money(l.unit_minor), money(l.amount_minor)]),
      notes: own.sort((a, b) => compareText(a.created_at, b.created_at)).map(n => [n.id, n.kind, n.cause, n.status, money(n.amount_minor), riyadh(n.created_at), n.refund_reference ?? '']),
    }
  })
}

const NOTICE = 'Dates are Asia/Riyadh (UTC+03:00). Money is shown in major units; the data files hold minor units and the exponent.'

export function indexText(blocks: Block[]): string {
  const out = [`Invoice index. ${NOTICE}`, '', SUMMARY_HEADERS.join('\t')]
  for (const block of blocks) out.push(block.summary.map(([, value]) => value).join('\t'))
  for (const block of blocks) {
    out.push('', `== ${block.title}`)
    for (const [name, value] of block.summary) out.push(`${name}: ${value}`)
    out.push('', 'Lines', LINE_HEADERS.join('\t'), ...block.lines.map(l => l.join('\t')))
    out.push('', 'Credit and debit notes', NOTE_HEADERS.join('\t'), ...block.notes.map(n => n.join('\t')))
  }
  return `${out.join('\n')}\n`
}

const esc = (value: string) => value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;')
const table = (headers: string[], rows: string[][]) =>
  `<table><thead><tr>${headers.map(h => `<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(r => `<tr>${r.map(c => `<td>${esc(c)}</td>`).join('')}</tr>`).join('')}</tbody></table>`

/** A static page: every value is HTML-escaped and it carries no script and no external resource. */
export function indexHtml(blocks: Block[]): string {
  const anchor = (i: number) => `invoice-${i + 1}`
  const body = [`<h1>Invoice index</h1>`, `<p>${esc(NOTICE)}</p>`,
    `<table><thead><tr>${SUMMARY_HEADERS.map(h => `<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${blocks.map((b, i) =>
      `<tr>${b.summary.map(([name, value]) => `<td>${name === 'Number' ? `<a href="#${anchor(i)}">${esc(value)}</a>` : esc(value)}</td>`).join('')}</tr>`).join('')}</tbody></table>`,
    ...blocks.map((b, i) => `<section id="${anchor(i)}"><h2>${esc(b.title)}</h2>${table(['Field', 'Value'], b.summary.map(([n, v]) => [n, v]))}<h3>Lines</h3>${table(LINE_HEADERS, b.lines)}<h3>Credit and debit notes</h3>${table(NOTE_HEADERS, b.notes)}</section>`)]
  return `<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><title>Invoice index</title><style>body{font-family:sans-serif;margin:1.5rem}table{border-collapse:collapse;margin:.5rem 0}th,td{border:1px solid #bbb;padding:.2rem .5rem;text-align:start}</style></head><body>\n${body.join('\n')}\n</body></html>\n`
}

export const README_TEXT = `LiwanOS billing archive
=======================

This folder is a read-only copy of the billing records of one LiwanOS control plane, taken in a single database snapshot.
You do not need LiwanOS to read it: every file is plain text (NDJSON, JSON, HTML) or the original uploaded file.

Files
-----
manifest.json    What the archive is: the source database and snapshot, row counts per table, control totals, anomalies, the checksum of the data.
SHA256SUMS       One line per file: the SHA-256 of the file and its path. Verify with:  sha256sum -c SHA256SUMS   (macOS: shasum -a 256 -c SHA256SUMS)
schema.json      Every table: its file, columns and types, key and order, the columns that are withheld (with the reason), and the rows that are left out.
tables/*.ndjson  One file per table, one JSON object per line, in primary key order. A line's columns follow schema.json.
receipts/        The files customers uploaded as proof of a bank transfer, named <receipt id>.<extension>. The matching row names the file and its SHA-256.
index.txt, index.html   One row per invoice, then each invoice with its lines and its credit and debit notes.

Reading the data
----------------
Timestamps are UTC with microseconds and end in Z. Dates are YYYY-MM-DD. The business time zone is Asia/Riyadh, UTC+03:00 all year; index.txt and index.html show Riyadh time.
Money is in minor units (halalas for SAR) with an exponent beside it: 11500 with exponent 2 is 115.00. Amounts in bigint and numeric columns are strings so no reader rounds them.
Credit and debit notes have no document number, only an id (a uuid).
Invoices issued before the seller block was stored on the invoice have no seller; the archive then shows the seller details held in the billing settings at the time of export,
and says so in seller_source (invoice, billing_settings_at_export or none). That fallback is never the invoice's own snapshot.
A void invoice has a status of void. Voids written before the process log existed have no step row in audit_events.
Draft invoices and the rows that belong only to them are left out and counted in manifest.json under exclusions. Rows that were hard deleted before the archive (drafts and
recorded transfer claims that were never completed) cannot be recovered from it.

Status and code legend
----------------------
invoice status:     draft (never issued, not archived), issued (open), paid, void (cancelled and replaced), credit_pending (a refund is owed).
invoice kind:       initial, change, renewal, adjustment.
adjustment kind:    credit_note (money owed back to the customer), debit_note.
adjustment status:  pending, applied, refunded, void.  cause: why it was raised (vendor_refund, duplicate_payment, provider_refund, payment_after_cancellation, automatic_refund, fulfillment_failure, transfer_rejected).
attempt status:     created, redirected, pending, succeeded, failed, canceled, unknown.  attempt kind: hosted_invoice, form, saved_card, bank_transfer.
order payment_state: not_required, awaiting_payment, paid, refund_pending, refunded, reversed.
entitlement source: billing (this control plane's own billing engine), billing_source (the Liwan instance bills the customer), manual (granted by the team). entitlement_source_switches has one row per change.
pack credit state:  unmapped (product code not known yet), held (waiting, see cause), credited, refused (see cause).

What is not in the archive
--------------------------
Card tokens (not even whether a saved card has one), provider secrets, payer links and customer portal links, confirmation codes, and the contact names and logins of administrators are never archived.
schema.json lists, per table, the columns that are withheld and why. Free-form operational detail (error texts, details of deletion steps) is withheld too; manifest.json counts what was dropped.

Checking an archive
-------------------
1. sha256sum -c SHA256SUMS   confirms that no file changed since the export. manifest.json lists the same hashes under files and their checksum under data_checksum.
2. Row counts: the number of lines of tables/<name>.ndjson equals tables.<name>.archived_rows in manifest.json; source_rows equals archived_rows plus the excluded rows.
3. Control totals: for each invoice, the lines that are not tax add up to subtotal_minor, the tax lines to tax_minor, and total_minor is their sum (lines may be negative).
   The sums per currency, exponent and status in manifest.json control_totals are recomputable from the NDJSON files.
4. Receipts: the SHA-256 of each file in receipts/ equals the sha256 column of its payment_receipts row.
The billing-archive tool does all four (verify) and can also compare with the live database (verify --against).
`
