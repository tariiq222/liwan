import { getHeader, getMethod, getRequestURL, send, setHeader, setResponseStatus, type H3Event } from 'h3'
import { RECEIPT_MEDIA_TYPES } from '@liwan/commercial-contracts'
import { PROXY_INVALID, readJsonObject, readReceiptBytes } from './body'
import { controlCall, controlFile, UPSTREAM_TIMEOUT_MS } from './control'
import { bffFail, respond } from './errors'
import { assertSameOrigin } from './origin'
import { clearSession, readSession, type AdminSession } from './session-cookie'
import { bffConfig } from './config'

const METHODS = ['GET', 'POST', 'PATCH', 'PUT']
const BROWSER_PREFIX = '/api/vendor/v1/'
const SEGMENT = '[A-Za-z0-9_-]+'

// The control-plane surface the vendor console uses (routes in apps/control-plane/src/http.ts and
// commercial/http.ts, commercial/routes-b.ts). Plain segments only: dots, percent escapes and backslashes can never match.
// Commercial routes are listed one by one: payment events, the payment simulator, renewals and
// the customer-facing /v1/customer/** surface are never reachable from the browser.
/** The one route whose body is a file; the receipt types are the contract's. */
const RECEIPT_UPLOAD = new RegExp(`^/v1/commercial/invoices/${SEGMENT}/receipts$`)
const RECEIPT_TYPES: readonly string[] = RECEIPT_MEDIA_TYPES
/** What a customer was sold: the agreements and their steps, and the guide prices sales reads beside them. */
const AGREEMENTS = /^\/v1\/commercial\/agreements$/
const AGREEMENT = new RegExp(`^/v1/commercial/agreements/${SEGMENT}$`)
const AGREEMENT_ACTION = new RegExp(`^/v1/commercial/agreements/${SEGMENT}/(issue|approve|return|discard|withdraw)$`)
const GUIDE_PRICES = /^\/v1\/commercial\/guide-prices$/
const ALLOWED = [
  new RegExp(`^/v1/(audit|context|operations|overview|targets|tenants|shared/tenants)(/${SEGMENT})*$`),
  // Catalog versions are read-only in the console; validation and publishing live in the release pipeline.
  /^\/v1\/catalog$/,
  AGREEMENTS, AGREEMENT, AGREEMENT_ACTION, GUIDE_PRICES,
  new RegExp(`^/v1/commercial/(customers|invoices)(/${SEGMENT})?$`),
  /^\/v1\/commercial\/(attention|catalog\/releases|clients|analytics)$/,
  new RegExp(`^/v1/commercial/orders/${SEGMENT}/(cancel|payment-attempts)$`),
  new RegExp(`^/v1/commercial/invoice-adjustments/${SEGMENT}/refund$`),
  // An automatic refund the worker cannot finish: check it again, release its hold, record the returned money. None of them moves money; the control plane's worker is the only path that does.
  new RegExp(`^/v1/commercial/invoice-adjustments/${SEGMENT}/automatic-refund/(check|release|record)$`),
  // Release 1 billing: the vendor-editable settings row, and recording a bank transfer against one invoice.
  /^\/v1\/commercial\/billing-settings$/,
  // Vendor-wide AI billing: top-up amounts, the conversion rate and the free allowances.
  /^\/v1\/commercial\/ai-billing-settings$/,
  new RegExp(`^/v1/commercial/invoices/${SEGMENT}/bank-transfer$`),
  // A sales-recorded transfer: the receipt file, the transfer that cites it, and finance's decision. Downloading a receipt and reading a customer's process log.
  RECEIPT_UPLOAD,
  new RegExp(`^/v1/commercial/invoices/${SEGMENT}/(recorded-transfer|transfer-review|transfer-claim/dismiss)$`),
  new RegExp(`^/v1/commercial/receipts/${SEGMENT}$`),
  new RegExp(`^/v1/commercial/customers/${SEGMENT}/process-log$`),
  // A2: the customer-requested refund. Creates the pending vendor credit note; the provider reference is recorded
  // through the existing invoice-adjustments refund route above.
  new RegExp(`^/v1/commercial/invoices/${SEGMENT}/refund-request$`),
  // Voiding an unpaid renewal invoice (the control plane needs the billing and subscription grants and a fresh step-up).
  new RegExp(`^/v1/commercial/invoices/${SEGMENT}/void$`),
  // The invoice as the customer prints it (the console's print route reads it).
  new RegExp(`^/v1/commercial/invoices/${SEGMENT}/document$`),
  // D8: the refund of a later AI top-up, which the general refund request refuses (not the customer's first payment).
  new RegExp(`^/v1/commercial/ai-topups/${SEGMENT}/refund$`),
  new RegExp(`^/v1/commercial/customers/${SEGMENT}/invitations$`),
  // Workspace deletions are the customer's own: the console reads every request and its run (plan, pre-checks, step ledger) and withdraws one on the customer's behalf. It cannot ask for or confirm one, or drive the run.
  /^\/v1\/commercial\/deletion-requests$/,
  new RegExp(`^/v1/commercial/customers/${SEGMENT}/deletion(/withdraw|/run)?$`),
  // The address on record that receives every control-plane mail for a workspace: the vendor changes it with a reason and a fresh step-up.
  new RegExp(`^/v1/commercial/customers/${SEGMENT}/admin-login$`),
  new RegExp(`^/v1/commercial/trials/${SEGMENT}/extend$`),
  // suspend and resume are separate actions the customer page offers; without them the console answered its own 404.
  new RegExp(`^/v1/commercial/subscriptions/${SEGMENT}(/(branches|usage|suspend|resume|cancel-renewal|resume-renewal|cancel-now|disable-auto-renew))?$`),
  // Removing a customer's saved card, and stopping its automatic renewal without touching the card: reason and fresh step-up, POST only.
  new RegExp(`^/v1/commercial/subscriptions/${SEGMENT}/payment-methods/${SEGMENT}/remove$`),
  /^\/v1\/platform\/ai-provider(\/(presets|models|test|redeliver))?$/,
  // The leads inbox: the list, the assignee choices (display names only) and one lead to read or change.
  new RegExp(`^/v1/leads(/${SEGMENT})?$`),
  // Tying a website lead to a customer, an existing one or a new one: POST only.
  new RegExp(`^/v1/leads/${SEGMENT}/customer$`),
  /^\/v1\/admin\/(me|accounts)$/,
  /^\/v1\/admin\/accounts\/[1-9][0-9]{0,15}\/(roles|disable|enable|reset)$/,
]
// The AI provider probes call a third party, and the control plane allows them 15 s (models) and two 20 s asks (test), apps/control-plane
// ai-provider/client.ts. The BFF must wait longer than that or it gives up with a 503 on a probe that is still running; the margin covers
// name resolution and the audit write. The other routes keep the default.
const SLOW_UPSTREAM = [
  { pattern: /^\/v1\/platform\/ai-provider\/models$/, timeoutMs: 30_000 },
  { pattern: /^\/v1\/platform\/ai-provider\/test$/, timeoutMs: 55_000 },
] as const

// A receipt is up to 5 MB: the default 10 s is short for the upload and the stored file's download.
const RECEIPT_TIMEOUT_MS = 30_000

/** The upstream timeout for a control-plane path (query ignored). */
export function upstreamTimeoutMs(path: string): number {
  const pathname = path.split('?', 1)[0]!
  return SLOW_UPSTREAM.find(route => route.pattern.test(pathname))?.timeoutMs ?? UPSTREAM_TIMEOUT_MS
}

// The models probe answers 502 with the provider's own failure code (apps/control-plane ai-provider/http.ts), which the AI page translates into a
// message. Only that route and only these codes reach the browser; every other 5xx is masked as 503.
const PROVIDER_ERROR_CODES = ['provider_timeout', 'provider_unreachable', 'provider_rate_limited', 'provider_error', 'provider_invalid_response'] as const
const PROVIDER_ERROR_ROUTE = /^\/v1\/platform\/ai-provider\/models$/

/** The 502 codes a control-plane path may show the browser (query ignored); none for every route but the models probe. */
export function upstreamPassThrough502(path: string): readonly string[] | undefined {
  return PROVIDER_ERROR_ROUTE.test(path.split('?', 1)[0]!) ? PROVIDER_ERROR_CODES : undefined
}

/** Routes whose method matters to the console: the allowlist is otherwise path-only. Each entry lists the methods the
 * console actually calls, so a stray POST cannot reach the control plane through a path that is only ever read. PUT is the guide prices' alone. */
const METHOD_BOUND = [
  { pattern: AGREEMENTS, methods: ['GET', 'POST'] },
  { pattern: AGREEMENT, methods: ['PATCH'] },
  { pattern: AGREEMENT_ACTION, methods: ['POST'] },
  { pattern: GUIDE_PRICES, methods: ['GET', 'PUT'] },
  { pattern: /^\/v1\/catalog$/, methods: ['GET'] },
  { pattern: /^\/v1\/commercial\/billing-settings$/, methods: ['GET', 'PATCH', 'POST'] },
  { pattern: /^\/v1\/commercial\/ai-billing-settings$/, methods: ['GET', 'PATCH'] },
  { pattern: new RegExp(`^/v1/commercial/invoices/${SEGMENT}/bank-transfer$`), methods: ['POST'] },
  { pattern: RECEIPT_UPLOAD, methods: ['POST'] },
  { pattern: new RegExp(`^/v1/commercial/invoices/${SEGMENT}/(recorded-transfer|transfer-review|transfer-claim/dismiss)$`), methods: ['POST'] },
  { pattern: new RegExp(`^/v1/commercial/receipts/${SEGMENT}$`), methods: ['GET'] },
  { pattern: new RegExp(`^/v1/commercial/customers/${SEGMENT}/process-log$`), methods: ['GET'] },
  { pattern: new RegExp(`^/v1/commercial/invoices/${SEGMENT}/refund-request$`), methods: ['POST'] },
  { pattern: new RegExp(`^/v1/commercial/invoices/${SEGMENT}/void$`), methods: ['POST'] },
  { pattern: new RegExp(`^/v1/commercial/invoices/${SEGMENT}/document$`), methods: ['GET'] },
  // The audit record of an invoice export (the file itself is built in the browser).
  { pattern: /^\/v1\/commercial\/invoices\/export$/, methods: ['POST'] },
  { pattern: new RegExp(`^/v1/commercial/invoice-adjustments/${SEGMENT}/automatic-refund/(check|release|record)$`), methods: ['POST'] },
  { pattern: new RegExp(`^/v1/commercial/ai-topups/${SEGMENT}/refund$`), methods: ['POST'] },
  { pattern: /^\/v1\/commercial\/deletion-requests$/, methods: ['GET'] },
  { pattern: new RegExp(`^/v1/commercial/customers/${SEGMENT}/deletion$`), methods: ['GET'] },
  { pattern: new RegExp(`^/v1/commercial/customers/${SEGMENT}/deletion/run$`), methods: ['GET'] },
  { pattern: new RegExp(`^/v1/commercial/customers/${SEGMENT}/deletion/withdraw$`), methods: ['POST'] },
  { pattern: new RegExp(`^/v1/commercial/customers/${SEGMENT}/admin-login$`), methods: ['PATCH'] },
  { pattern: new RegExp(`^/v1/commercial/subscriptions/${SEGMENT}/(disable-auto-renew|cancel-now)$`), methods: ['POST'] },
  { pattern: new RegExp(`^/v1/commercial/trials/${SEGMENT}/extend$`), methods: ['POST'] },
  { pattern: new RegExp(`^/v1/commercial/subscriptions/${SEGMENT}/payment-methods/${SEGMENT}/remove$`), methods: ['POST'] },
  // Delivering the stored AI provider configuration to the AI service's file again is a command: POST only.
  { pattern: /^\/v1\/platform\/ai-provider\/redeliver$/, methods: ['POST'] },
  { pattern: new RegExp(`^/v1/leads/${SEGMENT}/customer$`), methods: ['POST'] },
  // Team account actions and the shared job actions are commands: POST only.
  { pattern: /^\/v1\/admin\/accounts\/[1-9][0-9]{0,15}\/(roles|disable|enable|reset)$/, methods: ['POST'] },
  { pattern: new RegExp(`^/v1/shared/tenants/${SEGMENT}/jobs/${SEGMENT}/(recover|abandon)$`), methods: ['POST'] },
  // The shared backup flow: read the listing, approve a restore of one backup, queue a backup or a restore job.
  { pattern: new RegExp(`^/v1/shared/tenants/${SEGMENT}/backups$`), methods: ['GET'] },
  { pattern: new RegExp(`^/v1/shared/tenants/${SEGMENT}/(restore-approvals|jobs)$`), methods: ['POST'] },
  { pattern: new RegExp(`^/v1/shared/tenants/${SEGMENT}/restore-publications/${SEGMENT}$`), methods: ['GET', 'POST'] },
  { pattern: new RegExp(`^/v1/shared/tenants/${SEGMENT}/jobs/${SEGMENT}$`), methods: ['GET'] },
  { pattern: new RegExp(`^/v1/shared/tenants/${SEGMENT}/storage$`), methods: ['GET', 'POST'] },
] as const
const UNBOUND_METHODS = ['GET', 'POST', 'PATCH'] as const

/** Maps /api/vendor/v1/** to the control plane's /v1/**; anything outside the allowlist (the sign-in surface included) is 404. */
function upstreamPath(event: H3Event, method: string): string {
  const url = getRequestURL(event)
  if (!url.pathname.startsWith(BROWSER_PREFIX)) bffFail(404, 'not_found')
  const path = `/v1/${url.pathname.slice(BROWSER_PREFIX.length)}`
  const allowed = ALLOWED.some(pattern => pattern.test(path))
  if (!allowed) bffFail(404, 'not_found')
  const bound = METHOD_BOUND.find(route => route.pattern.test(path))
  const methods: readonly string[] = bound?.methods ?? UNBOUND_METHODS
  if (!methods.includes(method)) bffFail(405, 'method_not_allowed')
  return `${path}${url.search}`
}

const RECEIPT_DOWNLOAD = new RegExp(`^/v1/commercial/receipts/${SEGMENT}$`)
const SAFE_DISPOSITION = /^attachment; filename="[A-Za-z0-9._-]{1,80}"$/

/** A stored receipt leaves only as a download: the type is one of the three, the file is never rendered by the browser, and nothing is cached. */
async function sendReceiptFile(event: H3Event, path: string, session: AdminSession): Promise<unknown> {
  const result = await controlFile(event, { path, method: 'GET', session, timeoutMs: RECEIPT_TIMEOUT_MS })
  if (!('file' in result)) return respond(event, result.status, result.data)
  const { bytes, contentType, disposition } = result.file
  const type = contentType.split(';', 1)[0]!.trim().toLowerCase()
  setResponseStatus(event, 200)
  setHeader(event, 'content-type', RECEIPT_TYPES.includes(type) ? type : 'application/octet-stream')
  setHeader(event, 'content-disposition', SAFE_DISPOSITION.test(disposition) ? disposition : 'attachment; filename="receipt"')
  setHeader(event, 'x-content-type-options', 'nosniff')
  setHeader(event, 'cache-control', 'no-store')
  setHeader(event, 'content-security-policy', "default-src 'none'; sandbox")
  return send(event, Buffer.from(bytes))
}

/** Signed pass-through of one browser API call, as the account named by the session cookie. */
export async function proxyVendorRequest(event: H3Event): Promise<unknown> {
  bffConfig(event)
  const method = getMethod(event).toUpperCase()
  if (!METHODS.includes(method)) bffFail(405, 'method_not_allowed')
  const uploadsReceipt = method === 'POST' && RECEIPT_UPLOAD.test(`/v1/${getRequestURL(event).pathname.slice(BROWSER_PREFIX.length)}`)
  assertSameOrigin(event, uploadsReceipt ? RECEIPT_TYPES : undefined)
  const session = readSession(event)
  if (!session) return bffFail(401, 'unauthorized')
  const path = upstreamPath(event, method)
  if (RECEIPT_DOWNLOAD.test(path.split('?', 1)[0]!)) return sendReceiptFile(event, path, session)
  if (uploadsReceipt) {
    // The bytes are signed as received; the upstream judges the file against its declared type.
    const contentType = getHeader(event, 'content-type')!.split(';', 1)[0]!.trim().toLowerCase()
    const result = await controlCall(event, { path, method, body: new Uint8Array(await readReceiptBytes(event)), contentType, session, timeoutMs: RECEIPT_TIMEOUT_MS })
    if (result.status === 401) clearSession(event)
    return respond(event, result.status, result.data)
  }
  const body = method === 'GET' ? undefined : (await readJsonObject(event, PROXY_INVALID)).raw
  const result = await controlCall(event, { path, method, body, session, timeoutMs: upstreamTimeoutMs(path), passThrough502: upstreamPassThrough502(path) })
  if (result.status === 401) clearSession(event)
  return respond(event, result.status, result.data)
}
