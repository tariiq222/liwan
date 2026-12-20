// The agreements, guide prices and new customers of the mock control service: the agreement, guide price and customer routes over an in-memory store. Every body is read with the
// contract's own schemas and every price rule is the contract's own function, so the mock cannot accept or answer what the contract does not allow.
// The real rules (usage, catalog, orders, audit) are covered by the control plane's own tests.
import { createHash, randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createJiti } from 'jiti'

const contracts = await createJiti(import.meta.url).import('@liwan/commercial-contracts')
const fixtures = JSON.parse(readFileSync(resolve(import.meta.dirname, 'commercial-fixtures.json'), 'utf8'))

const uuid = suffix => `00000000-0000-4000-8000-${suffix.padStart(12, '0')}`
const [ALPHA, BETA, GAMMA] = fixtures.customers.items.map(customer => customer.id)
/** Not in the client list (the list specs count its rows): customers opened by their link, this one inside a paid month and the next inside its trial. */
export const PAID_CUSTOMER_ID = uuid('c004')
export const TRIAL_CUSTOMER_ID = uuid('c005')
/** A customer sold to before agreements: its converted agreement holds no application, storage that is not whole gigabytes, and no seller. */
export const CONVERTED_CUSTOMER_ID = uuid('c006')
/** The draft priced below the floor that waits for the owner. */
export const WAITING_AGREEMENT_ID = uuid('a0003')
const SELLER = { id: 3, display_name: 'Sara Sales' }
const DAY = 86_400_000
/** The AI allowance a deal gets without naming one. */
const AI_DEFAULT_UNITS = 1000
const riyadhDay = offset => contracts.riyadhDate(new Date(Date.now() + offset * DAY))
const digestOf = terms => createHash('sha256').update(JSON.stringify(terms)).digest('hex')

const terms = (over = {}) => ({
  catalog_release_id: fixtures.releases[0].id, apps: ['pmo'], users: 10, storage_mb: 20480, extra_branches: 1, ai_allowance_units: null, trial_days: 0,
  cadence: { unit: 'month', count: 1 }, term_months: 12, end_date: null, recurring_minor: 60000, setup_fee_minor: 0, currency: 'SAR', exponent: 2, starts: 'now', ...over,
})
const guideRow = (item, unit, guide, floor, included = 0) => ({ item, unit, guide_minor: guide, floor_minor: floor, currency: 'SAR', exponent: 2, included })
const seedGuidePrices = () => [['month', 1], ['year', 10]].flatMap(([unit, times]) => [
  guideRow('app:pmo', unit, 14900 * times, 11900 * times), guideRow('app:hr', unit, 19900 * times, 15900 * times), guideRow('app:meetings', unit, 0, 0),
  guideRow('user', unit, 2500 * times, 2000 * times, 3), guideRow('storage_gb', unit, 200 * times, 150 * times, 10), guideRow('branch', unit, 9900 * times, 7900 * times),
])

/** The agreement as the contract answers it: what the guide prices make of the terms is read now, and an approval is shown only while it covers the digest. */
function view(deals, row) {
  const guide = contracts.guideAndFloorMinor(row.terms, deals.guidePrices)
  const digest = digestOf(row.terms)
  return contracts.agreementSchema.parse({
    ...row, digest, ...guide, needs_approval: contracts.needsApproval(row.terms, deals.guidePrices, AI_DEFAULT_UNITS),
    approval: row.approval?.digest === digest ? { by: row.approval.by, at: row.approval.at } : null,
    withdrawable: row.status === 'issued',
  })
}
const row = (id, customer_id, status, over = {}) => ({
  id, customer_id, version: 1, origin: 'deal', status, edit_revision: 1, seller: SELLER, terms: terms(), issued_at: status === 'draft' ? null : '2026-10-01T08:00:00.000Z', approval: null, created_at: '2026-10-01T08:00:00.000Z', ...over,
})

function liveCustomer(id, name, state, agreementId) {
  const base = fixtures.customers.items[0].subscription
  const trial = state === 'trialing'
  const [start, end] = trial ? [riyadhDay(9), riyadhDay(39)] : [riyadhDay(-10), riyadhDay(20)]
  const revision = { ...base.applied, subscription_id: `sub-${id}`, customer_id: id, agreement_id: agreementId, period_start: start, period_end: end, term_start: start, term_end: riyadhDay(370) }
  return {
    id, name, tenant_id: 'tenant-1', commercial_setup_required: false,
    subscription: { ...base, id: `sub-${id}`, customer_id: id, state, applied: revision, current_period: { start, end: trial ? riyadhDay(9) : end }, target: revision, renewal_at: end, trial_ends_at: trial ? new Date(Date.now() + 9 * DAY).toISOString() : null },
  }
}

export const seedDeals = () => ({
  customers: [
    liveCustomer(PAID_CUSTOMER_ID, 'شركة النخيل للمقاولات', 'active', uuid('a0004')),
    liveCustomer(TRIAL_CUSTOMER_ID, 'مكتب الواحة الهندسي', 'trialing', uuid('a0005')),
    liveCustomer(CONVERTED_CUSTOMER_ID, 'مؤسسة المنارة للتجارة', 'active', uuid('a0006')),
  ],
  guidePrices: seedGuidePrices(),
  agreements: [
    row(uuid('a0001'), ALPHA, 'active'),
    row(uuid('a0002'), BETA, 'issued', { terms: terms({ recurring_minor: 34500 }), approval: { digest: digestOf(terms({ recurring_minor: 34500 })), by: { id: 1, display_name: 'Owner' }, at: '2026-10-01T07:00:00.000Z' } }),
    row(WAITING_AGREEMENT_ID, GAMMA, 'draft', { terms: terms({ apps: ['pmo', 'hr'], users: 12, recurring_minor: 40000, setup_fee_minor: 50000 }) }),
    row(uuid('a0004'), PAID_CUSTOMER_ID, 'active'),
    row(uuid('a0005'), TRIAL_CUSTOMER_ID, 'active', { terms: terms({ trial_days: 14, setup_fee_minor: 30000 }) }),
    row(uuid('a0006'), CONVERTED_CUSTOMER_ID, 'active', { origin: 'conversion', seller: null, terms: terms({ apps: [], users: 5, storage_mb: 1500, recurring_minor: 30000 }) }),
  ],
  slugs: new Set(['taken-address']), requests: new Map(), issued: new Map(),
  /** The next issue is carried out and its answer lost; `issueKeys` is every key the console sent. */
  loseIssueAnswer: false, issueKeys: [],
})

/** The drafts that wait for the owner, as items of the attention list. */
export const approvalItems = deals => deals.agreements.map(a => view(deals, a)).filter(a => contracts.agreementDisplayState(a) === 'awaiting_approval').map(a => ({
  kind: 'agreement_approval', customer_id: a.customer_id, tenant_id: null, operation_id: null, invoice_id: null, agreement_id: a.id, name: [...fixtures.customers.items, ...deals.customers].find(c => c.id === a.customer_id).name, since: a.created_at, detail: null,
}))

const AGREEMENT = /^\/v1\/commercial\/agreements\/([0-9a-f-]{36})(?:\/(issue|withdraw|approve))?$/
const CUSTOMER = /^\/v1\/commercial\/customers\/([0-9a-f-]{36})$/

/** What the release says about a set of applications: the refusal code, or null. */
function appsRefusal({ catalog_release_id: releaseId, apps }) {
  const release = fixtures.releases.find(item => item.id === releaseId)
  if (!release) return 'release_missing'
  const sold = apps.map(id => release.applications.find(app => app.id === id))
  if (sold.some(app => !app)) return 'unknown_app'
  if (sold.some(app => !app.sellable)) return 'app_not_sellable'
  if (sold.some(app => app.requires_apps.some(id => !apps.includes(id)))) return 'dependency_missing'
  return sold.some(app => app.conflicts_with_apps.some(id => apps.includes(id))) ? 'app_conflict' : null
}

/** Whether a fixed end leaves less than one cycle after billing starts. */
function endRefused({ subscription }, deal) {
  const trialEnd = subscription?.state === 'trialing' ? contracts.riyadhDate(new Date(subscription.trial_ends_at)) : null
  const starts = deal.starts === 'renewal' ? subscription.renewal_at : subscription?.applied ? trialEnd ?? riyadhDay(0) : riyadhDay(deal.trial_days)
  return contracts.endsTooEarly(deal, starts)
}

/**
 * `who`: { account, can(capability), steppedUp() }. Returns true when the request was one of these routes.
 * A customer the console created, or one opened by link, is served here; the others stay with the fixtures.
 */
export function handleDeals(req, res, url, body, deals, who, json) {
  const path = url.pathname
  const refuse = (code, extra = {}) => (json(res, contracts.AGREEMENT_REFUSALS[code], { code, ...extra }), true)
  const answer = (status, value) => (json(res, status, value), true)
  const read = (schema, value) => {
    const parsed = schema.safeParse(value)
    if (parsed.success) return parsed.data
    const issue = parsed.error.issues[0]
    refuse('invalid', { field: issue.path.join('.') || undefined })
    return null
  }
  const gate = (capabilities, stepUp = false) => {
    if (!capabilities.every(who.can)) return refuse('forbidden')
    return stepUp && !who.steppedUp() ? refuse('step_up_required') : false
  }

  const opened = CUSTOMER.exec(path)
  if (opened && req.method === 'GET') {
    const customer = deals.customers.find(item => item.id === opened[1])
    return customer ? answer(200, customer) : false
  }
  if (path === '/v1/commercial/customers' && req.method === 'POST') {
    if (gate(['vendor.tenants.manage', 'vendor.subscriptions.manage'])) return true
    const input = read(contracts.customerCreateSchema, body)
    if (!input) return true
    const replay = input.request_id && deals.requests.get(input.request_id)
    if (replay) return JSON.stringify(input) === replay.body ? answer(200, replay.customer) : refuse('idempotency_conflict')
    if (input.slug && deals.slugs.has(input.slug)) return refuse('workspace_slug_unavailable')
    const customer = { id: randomUUID(), name: input.name, tenant_id: input.tenant_id ?? null, commercial_setup_required: true, subscription: null }
    if (input.slug) deals.slugs.add(input.slug)
    deals.customers.push(customer)
    if (input.request_id) deals.requests.set(input.request_id, { body: JSON.stringify(input), customer })
    return answer(201, customer)
  }
  if (path === '/v1/commercial/guide-prices') {
    if (req.method === 'PUT') {
      if (gate(['vendor.pricing.manage'], true)) return true
      const input = read(contracts.guidePricePutSchema, body)
      if (!input) return true
      deals.guidePrices = input.items
    } else if (gate(['vendor.subscriptions.manage'])) return true
    return answer(200, contracts.guidePriceListSchema.parse({ items: deals.guidePrices, total: deals.guidePrices.length, ai_default_units: AI_DEFAULT_UNITS }))
  }
  if (path === '/v1/commercial/agreements') {
    if (gate(['vendor.subscriptions.manage'])) return true
    if (req.method === 'GET') {
      const query = read(contracts.agreementListQuerySchema, Object.fromEntries(url.searchParams))
      if (!query) return true
      const matching = deals.agreements.filter(a => (!query.customer_id || a.customer_id === query.customer_id) && (!query.status || a.status === query.status)).sort((a, b) => b.version - a.version)
      const from = ((query.page ?? 1) - 1) * contracts.AGREEMENT_PAGE_SIZE
      return answer(200, { items: matching.slice(from, from + contracts.AGREEMENT_PAGE_SIZE).map(a => view(deals, a)), total: matching.length })
    }
    const input = read(contracts.agreementDraftSchema, body)
    if (!input) return true
    const customer = [...fixtures.customers.items, ...deals.customers].find(item => item.id === input.customer_id)
    if (!customer) return refuse('not_found')
    if (!customer.tenant_id && gate(['vendor.tenants.manage'])) return true
    const own = deals.agreements.filter(a => a.customer_id === customer.id)
    if (own.some(a => a.status === 'draft' || a.status === 'issued')) return refuse('agreement_open')
    const apps = appsRefusal(input.terms)
    if (apps) return refuse(apps)
    if (endRefused(customer, input.terms)) return refuse('agreement_end_too_early', { field: 'end_date' })
    const created = row(randomUUID(), customer.id, 'draft', { version: own.length + 1, terms: input.terms, seller: { id: who.account.id, display_name: who.account.display_name }, created_at: new Date().toISOString() })
    deals.agreements.push(created)
    return answer(201, view(deals, created))
  }

  const match = AGREEMENT.exec(path)
  if (!match) return false
  const action = match[2] ?? { GET: 'read', PATCH: 'edit' }[req.method]
  if (gate([action === 'approve' ? 'vendor.deals.approve' : 'vendor.subscriptions.manage'], action === 'approve')) return true
  const found = deals.agreements.find(a => a.id === match[1])
  if (!found || !action) return refuse('not_found')
  if (action === 'read') return answer(200, view(deals, found))
  const schema = { edit: contracts.agreementEditSchema, issue: contracts.agreementIssueRequestSchema, approve: contracts.agreementApproveRequestSchema, withdraw: contracts.agreementWithdrawRequestSchema }[action]
  const input = read(schema, body)
  if (!input) return true
  if (action === 'issue') {
    deals.issueKeys.push(input.idempotency_key)
    const replay = deals.issued.get(input.idempotency_key)
    if (replay) return replay.agreement.id === found.id ? answer(200, { ...replay, replay: true }) : refuse('idempotency_conflict')
  }
  if (action === 'withdraw' ? found.status !== 'issued' : found.status !== 'draft') return refuse(action === 'withdraw' ? 'agreement_not_issued' : 'agreement_not_draft')
  if (input.edit_revision !== found.edit_revision || (action === 'approve' && input.digest !== digestOf(found.terms))) return refuse('revision_conflict')

  if (action === 'edit') {
    const apps = appsRefusal(input.terms)
    if (apps) return refuse(apps)
    if (endRefused([...fixtures.customers.items, ...deals.customers].find(c => c.id === found.customer_id), input.terms)) return refuse('agreement_end_too_early', { field: 'end_date' })
    Object.assign(found, { terms: input.terms, approval: null, edit_revision: found.edit_revision + 1 })
  } else if (action === 'approve') {
    Object.assign(found, { approval: { digest: input.digest, by: { id: who.account.id, display_name: who.account.display_name }, at: new Date().toISOString() }, edit_revision: found.edit_revision + 1 })
  } else if (action === 'withdraw') {
    Object.assign(found, { status: 'withdrawn', edit_revision: found.edit_revision + 1 })
  } else {
    const shown = view(deals, found)
    if (shown.needs_approval && !shown.approval) return refuse('approval_required')
    Object.assign(found, { status: 'issued', issued_at: new Date().toISOString(), edit_revision: found.edit_revision + 1 })
    const order = found.terms.starts === 'renewal' ? null : { ...fixtures.customers.items[1].subscription.pending_order, id: `order-${found.id}`, customer_id: found.customer_id, due_now: { currency: 'SAR', exponent: 2, minor: contracts.firstInvoiceTotalMinor(found.terms) }, created_at: found.issued_at }
    const issued = contracts.agreementIssueAnswerSchema.parse({ agreement: view(deals, found), order, replay: false })
    deals.issued.set(input.idempotency_key, issued)
    if (deals.loseIssueAnswer) { deals.loseIssueAnswer = false; return answer(503, { code: 'vendor_unavailable' }) }
    return answer(200, issued)
  }
  return answer(200, view(deals, found))
}
