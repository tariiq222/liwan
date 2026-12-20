// The leads inbox of the mock control service: the routes of apps/control-plane/src/leads/http.ts over an in-memory list.
// Only what the console needs to be exercised: the capability gate, the filters, the paging, the edit revision (409) and the
// assignee choices. The real rules and the audit row are covered by the control plane's own leads-http.live.test.ts.
import { PAID_CUSTOMER_ID } from './agreements-mock.mjs'

const PAGE = 25
const STATUSES = ['new', 'contacted', 'qualified', 'won', 'lost']
const ELIGIBLE = [{ id: 1, display_name: 'Owner' }, { id: 3, display_name: 'Sara Sales' }]
const FORMER = { id: 9, display_name: 'Former seller' }
const LEAD_ID = /^\/v1\/leads\/([0-9a-f-]{36})$/
const LEAD_LINK = /^\/v1\/leads\/([0-9a-f-]{36})\/customer$/
const SOURCES = ['website', 'tenant_change']
const TENANT = { id: PAID_CUSTOMER_ID, name: 'شركة النخيل للمقاولات' }

const lead = (n, over = {}) => ({
  id: `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`, created_at: `2026-12-${String(10 + (n % 9)).padStart(2, '0')}T08:00:00.000Z`, updated_at: '2026-12-18T08:00:00.000Z',
  name: `Lead ${n}`, company: `Company ${n}`, users: 10 + n, status: 'new', assignee: null, email: `lead${n}@acme.example`, mobile: '+966501234567', message: `Hello ${n}`, lang: 'ar', utm: {}, revision: 1, source: 'website', customer: null, request: null, ...over,
})

export const seedLeads = () => [
  lead(1, { name: 'مها العتيبي', company: 'Al Majd International Trading Company Limited', message: `https://example.com/${'a'.repeat(160)}`, utm: { utm_source: 'google' } }),
  lead(2, { status: 'contacted', assignee: ELIGIBLE[1] }),
  lead(3, { status: 'qualified', assignee: FORMER }),
  // A tenant asking to change its subscription: the lead already has its customer and the request.
  lead(4, { name: 'هدى العتيبي', company: TENANT.name, source: 'tenant_change', customer: TENANT, email: 'huda@nakheel.example', mobile: null, users: 40,
    message: 'نحتاج زيادة عدد المستخدمين إلى أربعين وتفعيل تطبيق المالية.', request: { topics: ['users', 'apps'], requested: { users: 40, app_ids: ['finance'], extra_branches: 2 } } }),
  ...Array.from({ length: 26 }, (_, i) => lead(10 + i)),
]

/** `state.leads`: { items, failNext }; a lead is linked to one of `state.deals.customers`. `canManage`: the signed-in account holds vendor.leads.manage. Returns true when the route was one of the leads routes. */
export function handleLeads(req, res, url, body, state, canManage, json) {
  if (url.pathname !== '/v1/leads' && url.pathname !== '/v1/leads/assignees' && !LEAD_ID.test(url.pathname) && !LEAD_LINK.test(url.pathname)) return false
  if (!canManage) { json(res, 403, { code: 'forbidden' }); return true }
  const { items } = state.leads
  const link = LEAD_LINK.exec(url.pathname)
  if (link) {
    const target = items.find(l => l.id === link[1])
    if (req.method !== 'POST' || !target) { json(res, target ? 404 : 404, { code: 'not_found' }); return true }
    if (body.revision !== target.revision) { json(res, 409, { code: 'conflict' }); return true }
    if (target.customer) { json(res, 409, { code: 'lead_already_linked' }); return true }
    const known = state.deals.customers.find(customer => customer.id === body.customer_id)
    if (body.customer_id !== undefined && !known) { json(res, 404, { code: 'not_found' }); return true }
    target.customer = known ? { id: known.id, name: known.name } : { id: '00000000-0000-4000-8000-0000000000c2', name: body.customer.name }
    target.revision += 1
    json(res, 201, target)
    return true
  }
  if (url.pathname === '/v1/leads/assignees') {
    const holders = url.searchParams.get('for') === 'filter' && items.some(l => l.assignee?.id === FORMER.id) ? [FORMER] : []
    json(res, 200, { items: [...ELIGIBLE, ...holders] })
    return true
  }
  const one = LEAD_ID.exec(url.pathname)
  if (!one) {
    const status = url.searchParams.get('status'), assignee = url.searchParams.get('assignee'), q = url.searchParams.get('q')?.toLowerCase()
    const source = url.searchParams.get('source'), customer = url.searchParams.get('customer_id')
    if (source && !SOURCES.includes(source)) { json(res, 422, { code: 'invalid' }); return true }
    const page = Number(url.searchParams.get('page') ?? 1)
    if (status && !STATUSES.includes(status)) { json(res, 422, { code: 'invalid' }); return true }
    const matching = items.filter(l => (!status || l.status === status)
      && (!assignee || (assignee === 'unassigned' ? !l.assignee : String(l.assignee?.id) === assignee))
      && (!source || l.source === source) && (!customer || l.customer?.id === customer)
      && (!q || [l.name, l.company, l.email, l.mobile].some(v => v?.toLowerCase().includes(q))))
      .sort((a, b) => b.created_at.localeCompare(a.created_at) || b.id.localeCompare(a.id))
    const strip = ({ email, mobile, message, lang, utm, revision, ...rest }) => rest
    json(res, 200, { items: matching.slice((page - 1) * PAGE, page * PAGE).map(strip), total: matching.length })
    return true
  }
  const found = items.find(l => l.id === one[1])
  if (!found) { json(res, 404, { code: 'not_found' }); return true }
  if (req.method === 'GET') { json(res, 200, found); return true }
  if (req.method !== 'PATCH') { json(res, 404, { code: 'not_found' }); return true }
  if (state.leads.failNext) { state.leads.failNext = false; json(res, 503, { code: 'admin_unavailable' }); return true }
  if (body.revision !== found.revision) { json(res, 409, { code: 'conflict' }); return true }
  if (body.status !== undefined && !STATUSES.includes(body.status)) { json(res, 422, { code: 'invalid' }); return true }
  if (body.assignee_id !== undefined && body.assignee_id !== null && body.assignee_id !== found.assignee?.id && !ELIGIBLE.some(a => a.id === body.assignee_id)) { json(res, 422, { code: 'invalid' }); return true }
  if (body.status !== undefined) found.status = body.status
  if (body.assignee_id !== undefined) found.assignee = body.assignee_id === null ? null : [...ELIGIBLE, FORMER].find(a => a.id === body.assignee_id)
  found.revision += 1
  found.updated_at = new Date().toISOString()
  json(res, 200, found)
  return true
}
