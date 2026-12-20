// The agreements, guide prices and new customers of the mock control service: the agreement, guide price and customer routes over an in-memory store. Every body is read with the
// contract's own schemas and every price rule is the contract's own function, so the mock cannot accept or answer what the contract does not allow.
// The real rules (usage, catalog, orders, audit) are covered by the control plane's own tests.
import { createHash, randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createJiti } from 'jiti'

const contracts = await createJiti(import.meta.url).import('@liwan/commercial-contracts')
const { agreementFlow } = await createJiti(import.meta.url).import('@liwan/commercial-contracts/testing')
const fixtures = JSON.parse(readFileSync(resolve(import.meta.dirname, 'commercial-fixtures.json'), 'utf8'))

const uuid = suffix => `00000000-0000-4000-8000-${suffix.padStart(12, '0')}`
const [ALPHA, BETA, GAMMA] = fixtures.customers.items.map(customer => customer.id)
/** Not in the client list (the list specs count its rows): customers opened by their link, this one inside a paid month and the next inside its trial. */
export const PAID_CUSTOMER_ID = uuid('c004')
export const TRIAL_CUSTOMER_ID = uuid('c005')
/** A customer sold to before agreements: its converted agreement holds no application, storage that is not whole gigabytes, and no seller. */
export const CONVERTED_CUSTOMER_ID = uuid('c006')
/** A customer whose first deal is issued and not delivered, and one with a smaller agreement scheduled for its renewal. */
export const ISSUED_CUSTOMER_ID = uuid('c007')
export const SCHEDULED_CUSTOMER_ID = uuid('c008')
export const ISSUED_AGREEMENT_ID = uuid('a0007')
export const SCHEDULED_AGREEMENT_ID = uuid('a0009')
/** A customer whose increase was issued ten days ago and is not paid: its order asks what was left of the period that day. */
export const INCREASE_CUSTOMER_ID = uuid('c009')
export const INCREASE_AGREEMENT_ID = uuid('a0011')
export const INCREASE_DUE_MINOR = 15000
/** A cancelled customer: its workspace still holds more users than a small deal allows. */
export const CANCELLED_CUSTOMER_ID = uuid('c010')
export const CANCELLED_USERS = 7
/** The agreements in force of the customers opened by their link. */
export const PAID_AGREEMENT_ID = uuid('a0004')
export const TRIAL_AGREEMENT_ID = uuid('a0005')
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

const sar = minor => ({ currency: 'SAR', exponent: 2, minor })
const customerOf = (deals, id) => [...fixtures.customers.items, ...deals.customers].find(c => c.id === id)
/** A first deal, and the next one of a cancelled customer, change nothing that runs. */
const runs = subscription => Boolean(subscription?.applied) && subscription.state !== 'cancelled'
/** What the order of these terms asks on the day it is placed. Nothing is owed while a trial runs. */
function orderDue(deals, { customer_id, terms: to }) {
  const { subscription } = customerOf(deals, customer_id)
  if (!runs(subscription)) return to.trial_days ? 0 : contracts.firstInvoiceTotalMinor(to)
  const from = deals.agreements.find(a => a.customer_id === customer_id && a.status === 'active').terms
  return contracts.changeDueMinor({ from, to, effective_date: riyadhDay(0), period: subscription.current_period, in_trial: subscription.state === 'trialing' })
}

/** What the order of this row asks, with the order and its invoice. */
const asked = row => ({ amount: row.due, order_id: `order-${row.id}`, invoice_id: row.due.minor ? `inv-${row.id}` : null })

/** Where a row stands. The real rule is the control plane's: this one covers what the console itself can cause, and `row.flow` (set by `/__mock/agreement-flow`) the rest. */
function flowOf(deals, row, waitsFor, approval) {
  if (row.flow) return row.flow
  const { subscription } = customerOf(deals, row.customer_id)
  const on = subscription?.renewal_at ?? null, since = row.moved_at ?? row.created_at
  if (row.status === 'draft') {
    if (row.returned) return agreementFlow({ next: 'revise', reason: 'returned', returned: row.returned, since: row.returned.at })
    if (waitsFor && !approval) return agreementFlow({ stage: 'awaiting_approval', turn: 'owner', next: 'approve', reason: waitsFor, since })
    return agreementFlow({ reason: approval ? 'approved' : null, since: approval?.at ?? since })
  }
  // Nothing is owed while a trial runs, so it goes straight to the workspace.
  if (row.status === 'issued' && row.terms.starts === 'now' && (runs(subscription) ? subscription.state === 'trialing' : row.terms.trial_days > 0)) return agreementFlow({ stage: 'issued', turn: 'system', next: 'deliver', ...asked(row), since })
  if (row.status === 'issued') return row.terms.starts === 'renewal' ? agreementFlow({ stage: 'scheduled', turn: 'system', next: 'start_at_renewal', on, since }) : agreementFlow({ stage: 'issued', turn: 'customer', next: 'pay', on: riyadhDay(7), ...asked(row), since })
  if (row.status !== 'active') return agreementFlow({ stage: row.status, turn: 'none', next: 'none', since })
  return subscription?.state === 'trialing'
    ? agreementFlow({ stage: 'active', turn: 'system', next: 'first_invoice', reason: 'trial', on: contracts.riyadhDate(new Date(subscription.trial_ends_at)), since })
    : agreementFlow({ stage: 'active', turn: 'system', next: 'none', on, since })
}

/** The agreement as the contract answers it: what the guide prices make of the terms is read now, and an approval is shown only while it covers the digest. */
function view(deals, row) {
  const guide = contracts.guideAndFloorMinor(row.terms, deals.guidePrices)
  const digest = digestOf(row.terms)
  const waitsFor = contracts.approvalReason(row.terms, deals.guidePrices, AI_DEFAULT_UNITS)
  const approval = row.approval?.digest === digest ? { by: row.approval.by, at: row.approval.at } : null
  const { returned: _returned, moved_at: _movedAt, due: _due, ...stored } = row
  const flow = flowOf(deals, row, waitsFor, approval)
  return contracts.agreementSchema.parse({
    ...stored, digest, ...guide, needs_approval: waitsFor !== null, approval, flow,
    // What is on its way or delivered is not taken back, nor one whose transfer is being settled.
    withdrawable: row.status === 'issued' && !['deliver', 'repair_delivery', 'review_transfer'].includes(flow.next),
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
    subscription: { ...base, id: `sub-${id}`, customer_id: id, state, ended_on: state === 'cancelled' ? riyadhDay(-5) : null, applied: revision, current_period: { start, end: trial ? riyadhDay(9) : end }, target: revision, renewal_at: end, trial_ends_at: trial ? new Date(Date.now() + 9 * DAY).toISOString() : null },
  }
}

/** A customer who has not paid the first invoice of these terms. */
function newCustomer(id, name, agreementId, deal) {
  const base = fixtures.customers.items[1].subscription
  const order = { ...base.pending_order, id: `order-${agreementId}`, customer_id: id, subscription_id: `sub-${id}`, due_now: sar(contracts.firstInvoiceTotalMinor(deal)) }
  return { id, name, tenant_id: 'tenant-1', commercial_setup_required: false, subscription: { ...base, id: `sub-${id}`, customer_id: id, target: { ...base.target, subscription_id: `sub-${id}`, customer_id: id, agreement_id: agreementId }, pending_order: order } }
}

/** A running customer whose increase waits for payment. */
function increasedCustomer(id, name) {
  const customer = liveCustomer(id, name, 'active', uuid('a0010'))
  return { ...customer, subscription: { ...customer.subscription, pending_order: { ...fixtures.customers.items[1].subscription.pending_order, id: `order-${INCREASE_AGREEMENT_ID}`, customer_id: id, subscription_id: customer.subscription.id, kind: 'change', due_now: sar(INCREASE_DUE_MINOR) } } }
}

export const seedDeals = () => ({
  customers: [
    liveCustomer(PAID_CUSTOMER_ID, 'شركة النخيل للمقاولات', 'active', uuid('a0004')),
    liveCustomer(TRIAL_CUSTOMER_ID, 'مكتب الواحة الهندسي', 'trialing', uuid('a0005')),
    liveCustomer(CONVERTED_CUSTOMER_ID, 'مؤسسة المنارة للتجارة', 'active', uuid('a0006')),
    newCustomer(ISSUED_CUSTOMER_ID, 'شركة البيان للتوريد', ISSUED_AGREEMENT_ID, terms({ setup_fee_minor: 50000 })),
    liveCustomer(SCHEDULED_CUSTOMER_ID, 'شركة السدرة للخدمات', 'active', uuid('a0008')),
    increasedCustomer(INCREASE_CUSTOMER_ID, 'شركة الرواد للصيانة'),
    liveCustomer(CANCELLED_CUSTOMER_ID, 'مؤسسة الساحل للتشغيل', 'cancelled', uuid('a0012')),
  ],
  guidePrices: seedGuidePrices(),
  agreements: [
    row(uuid('a0001'), ALPHA, 'active'),
    row(uuid('a0002'), BETA, 'issued', { due: sar(34500), terms: terms({ recurring_minor: 34500 }), approval: { digest: digestOf(terms({ recurring_minor: 34500 })), by: { id: 1, display_name: 'Owner' }, at: '2026-10-01T07:00:00.000Z' } }),
    row(WAITING_AGREEMENT_ID, GAMMA, 'draft', { terms: terms({ apps: ['pmo', 'hr'], users: 12, recurring_minor: 40000, setup_fee_minor: 50000 }) }),
    row(uuid('a0004'), PAID_CUSTOMER_ID, 'active'),
    row(uuid('a0005'), TRIAL_CUSTOMER_ID, 'active', { terms: terms({ trial_days: 14, setup_fee_minor: 30000 }) }),
    row(uuid('a0006'), CONVERTED_CUSTOMER_ID, 'active', { origin: 'conversion', seller: null, terms: terms({ apps: [], users: 5, storage_mb: 1500, recurring_minor: 30000 }) }),
    row(ISSUED_AGREEMENT_ID, ISSUED_CUSTOMER_ID, 'issued', { due: sar(110000), terms: terms({ setup_fee_minor: 50000 }) }),
    row(uuid('a0008'), SCHEDULED_CUSTOMER_ID, 'active', { terms: terms({ users: 15, recurring_minor: 75000 }) }),
    row(SCHEDULED_AGREEMENT_ID, SCHEDULED_CUSTOMER_ID, 'issued', { version: 2, terms: terms({ users: 5, recurring_minor: 40000, setup_fee_minor: 25000, starts: 'renewal' }) }),
    row(uuid('a0010'), INCREASE_CUSTOMER_ID, 'active'),
    row(INCREASE_AGREEMENT_ID, INCREASE_CUSTOMER_ID, 'issued', { version: 2, due: sar(INCREASE_DUE_MINOR), terms: terms({ users: 15, recurring_minor: 75000 }), issued_at: new Date(Date.now() - 10 * DAY).toISOString() }),
    row(uuid('a0012'), CANCELLED_CUSTOMER_ID, 'ended'),
  ],
  slugs: new Set(['taken-address']), requests: new Map(), issued: new Map(),
  /** The next issue is carried out and its answer lost; `issueKeys` is every key the console sent. */
  loseIssueAnswer: false, issueKeys: [],
})

/** The customer's first order in each step that follows its invoice: paid on its way, stuck, or given back. */
const ORDER_AT = { deliver: ['paid', 'applying'], repair_delivery: ['paid', 'needs_intervention'], withdraw: ['refunded', 'not_started'] }
/** Puts a deal where a test needs it, with the days of its own customer and the order as it would stand then. */
export function placeDeal(deals, id, flow) {
  const found = deals.agreements.find(a => a.id === id)
  if (!found) return false
  const { subscription } = customerOf(deals, found.customer_id)
  const since = new Date(Date.now() - 3 * DAY).toISOString()
  const on = flow.on && (flow.next === 'pay' ? riyadhDay(4) : !subscription?.renewal_at ? riyadhDay(30) : flow.reason === 'ending' ? contracts.lastServiceDay(subscription.renewal_at) : subscription.state === 'trialing' ? contracts.riyadhDate(new Date(subscription.trial_ends_at)) : subscription.renewal_at)
  const status = { awaiting_approval: 'draft', scheduled: 'issued' }[flow.stage] ?? flow.stage
  Object.assign(found, {
    status, issued_at: status === 'draft' ? null : since,
    flow: agreementFlow({ ...flow, since, on, amount: flow.amount && (found.due ?? flow.amount), returned: flow.returned && { ...flow.returned, at: since }, limit: flow.limit && { ...flow.limit, observed_at: new Date().toISOString() } }),
  })
  if (flow.stage === 'issued' && subscription?.pending_order) {
    const [payment_state, fulfillment_state] = ORDER_AT[flow.next] ?? ['awaiting_payment', 'not_started']
    Object.assign(subscription.pending_order, { payment_state, fulfillment_state })
  }
  return true
}

const ITEM_OF = { approve: ['agreement_approval', 'vendor.deals.approve'], revise: ['agreement_returned', 'vendor.subscriptions.manage'], fit_usage: ['agreement_above_usage', 'vendor.read'] }
/** The deals that need someone, as items of the attention list: only what the caller may act on. */
export const dealItems = (deals, can) => deals.agreements.map(a => view(deals, a)).filter(a => ITEM_OF[a.flow.next] && can(ITEM_OF[a.flow.next][1])).map(a => ({
  kind: ITEM_OF[a.flow.next][0], customer_id: a.customer_id, tenant_id: null, operation_id: null, invoice_id: null, agreement_id: a.id, name: customerOf(deals, a.customer_id).name, since: a.flow.since, detail: a.flow.limit ? `${a.flow.limit.key} ${a.flow.limit.used}/${a.flow.limit.agreed}` : null,
}))

const AGREEMENT = /^\/v1\/commercial\/agreements\/([0-9a-f-]{36})(?:\/(issue|withdraw|approve|return|discard))?$/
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
  const starts = deal.starts === 'renewal' ? subscription.renewal_at : runs(subscription) ? trialEnd ?? riyadhDay(0) : riyadhDay(deal.trial_days)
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
    const customer = customerOf(deals, input.customer_id)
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
  const byOwner = action === 'approve' || action === 'return'
  if (gate([byOwner ? 'vendor.deals.approve' : 'vendor.subscriptions.manage'], byOwner)) return true
  const found = deals.agreements.find(a => a.id === match[1])
  if (!found || !action) return refuse('not_found')
  if (action === 'read') return answer(200, view(deals, found))
  const schema = { edit: contracts.agreementEditSchema, issue: contracts.agreementIssueRequestSchema, approve: contracts.agreementApproveRequestSchema, return: contracts.agreementReturnRequestSchema, discard: contracts.agreementDiscardRequestSchema, withdraw: contracts.agreementWithdrawRequestSchema }[action]
  const input = read(schema, body)
  if (!input) return true
  if (action === 'issue') {
    deals.issueKeys.push(input.idempotency_key)
    const replay = deals.issued.get(input.idempotency_key)
    if (replay) return replay.agreement.id === found.id ? answer(200, { ...replay, replay: true }) : refuse('idempotency_conflict')
  }
  if (action === 'withdraw' ? found.status !== 'issued' : found.status !== 'draft') return refuse(action === 'withdraw' ? 'agreement_not_issued' : 'agreement_not_draft')
  if (input.edit_revision !== found.edit_revision || (byOwner && input.digest !== digestOf(found.terms))) return refuse('revision_conflict')

  if (action === 'edit') {
    const apps = appsRefusal(input.terms)
    if (apps) return refuse(apps)
    if (endRefused(customerOf(deals, found.customer_id), input.terms)) return refuse('agreement_end_too_early', { field: 'end_date' })
    Object.assign(found, { terms: input.terms, approval: null, returned: null, flow: undefined, moved_at: new Date().toISOString(), edit_revision: found.edit_revision + 1 })
  } else if (action === 'approve') {
    Object.assign(found, { approval: { digest: input.digest, by: { id: who.account.id, display_name: who.account.display_name }, at: new Date().toISOString() }, returned: null, flow: undefined, edit_revision: found.edit_revision + 1 })
  } else if (action === 'return') {
    if (view(deals, found).flow.next !== 'approve') return refuse('approval_not_required')
    Object.assign(found, { returned: { by: { id: who.account.id, display_name: who.account.display_name }, at: new Date().toISOString(), reason: input.reason }, edit_revision: found.edit_revision + 1 })
  } else if (action === 'withdraw' || action === 'discard') {
    Object.assign(found, { status: 'withdrawn', flow: undefined, moved_at: new Date().toISOString(), edit_revision: found.edit_revision + 1 })
  } else {
    const shown = view(deals, found)
    if (shown.needs_approval && !shown.approval) return refuse('approval_required')
    if (found.customer_id === CANCELLED_CUSTOMER_ID && found.terms.users < CANCELLED_USERS) return refuse('downgrade_below_usage', { field: 'users.limit', detail: { used: String(CANCELLED_USERS) } })
    Object.assign(found, { status: 'issued', issued_at: new Date().toISOString(), moved_at: new Date().toISOString(), edit_revision: found.edit_revision + 1 })
    if (found.terms.starts === 'now') found.due = sar(orderDue(deals, found))
    const order = found.terms.starts === 'renewal' ? null : { ...fixtures.customers.items[1].subscription.pending_order, id: `order-${found.id}`, customer_id: found.customer_id, due_now: found.due, created_at: found.issued_at }
    const issued = contracts.agreementIssueAnswerSchema.parse({ agreement: view(deals, found), order, replay: false })
    deals.issued.set(input.idempotency_key, issued)
    if (deals.loseIssueAnswer) { deals.loseIssueAnswer = false; return answer(503, { code: 'vendor_unavailable' }) }
    return answer(200, issued)
  }
  return answer(200, view(deals, found))
}
