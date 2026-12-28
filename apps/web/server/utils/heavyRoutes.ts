export type HeavyKind = 'read' | 'write'

const METHODS: Record<HeavyKind, readonly string[]> = { read: ['GET', 'HEAD'], write: ['POST'] }
const ID = '[0-9]+'

// Explicit, anchored allowlist of Odoo routes known to be slow at production volume.
// Every entry mirrors a controller route; there are no prefix matches.
const HEAVY_ROUTES: ReadonlyArray<{ kind: HeavyKind; pattern: RegExp }> = [
  // Finance reports (liwan_finance)
  { kind: 'read', pattern: /^\/api\/v1\/finance\/reports\/(?:aged-partner-balance|analytic(?:\/lines)?|balance-sheet|budget-vs-actual|cash-flow|general-ledger|partner-statement|profit-loss|trial-balance|vat|vat-return(?:\/items)?|withholding|zakat-base)$/ },
  // Finance bulk posting and depreciation (liwan_finance)
  { kind: 'write', pattern: /^\/api\/v1\/finance\/assets\/compute-depreciation$/ },
  { kind: 'write', pattern: new RegExp(`^/api/v1/finance/(?:entries|invoices|payments)/${ID}/post$`) },
  // Payroll compute/post (liwan_hr, liwan_hr_finance), its kept salary files (a POST) and its GOSI statement (liwan_hr)
  { kind: 'write', pattern: new RegExp(`^/api/v1/hr/payroll/runs/${ID}/(?:compute|post)$`) },
  { kind: 'write', pattern: new RegExp(`^/api/v1/hr/payroll/runs/${ID}/(?:bank-file|wps-file)$`) },
  { kind: 'read', pattern: new RegExp(`^/api/v1/hr/payroll/runs/${ID}/gosi-statement$`) },
  // Project portfolio reports (liwan_pmo)
  { kind: 'read', pattern: /^\/api\/v1\/reports\/projects\/(?:summary|analytics)$/ },
  // Sales reports and their export (liwan_sales)
  { kind: 'read', pattern: /^\/api\/v1\/sales\/reports\/(?:summary|breakdown|export)$/ },
  // PDF documents (liwan_meetings, liwan_finance, liwan_sales, liwan_purchase, liwan_sales_subscriptions), the customer's public quotation PDF included
  // (liwan_sales limits it per quotation, so the heavy pool is not open to one leaked link)
  { kind: 'read', pattern: new RegExp(`^/api/v1/(?:meetings/${ID}/minutes\\.pdf|finance/invoices/${ID}/pdf|sales/orders/${ID}/pdf|purchase/orders/${ID}/pdf|subscriptions/${ID}/contract/pdf|public/sales/quotations/${ID}/pdf)$`) },
  // CRM lead export (a GET) and import column detection, preview and commit (POSTs) (liwan_crm)
  { kind: 'read', pattern: /^\/api\/v1\/crm\/export$/ },
  { kind: 'write', pattern: /^\/api\/v1\/crm\/imports(?:\/preview|\/columns)?$/ },
  // Customer messages: contact import and conversations CSV export (liwan_inbox)
  { kind: 'write', pattern: /^\/api\/v1\/inbox\/contacts\/import$/ },
  { kind: 'read', pattern: /^\/api\/v1\/inbox\/conversations\/export\.csv$/ },
  // Customer messages: WhatsApp template submit to Meta and template sync with Meta (liwan_inbox)
  { kind: 'write', pattern: new RegExp(`^/api/v1/inbox/channels/${ID}/templates(?:/sync)?$`) },
]

/** Classify a request: `read` (report, file, PDF) or `write` (bulk posting, compute), `null` when it is not an
 * allowlisted heavy route. @param path canonical request pathname without the query string (see `canonicalApiPath`) */
export function heavyRouteKind(method: string, path: string): HeavyKind | null {
  return HEAVY_ROUTES.find(route => METHODS[route.kind].includes(method) && route.pattern.test(path))?.kind ?? null
}
