// Part of the Plan 6e mock stack. A stub control plane for the customer BFF: /api/commercial/v1/<p> is
// forwarded to /v1/customer/<p>. Read-only fixtures; state-changing requests answer 501, except opening a card form session
// for the one payable order (below), so the pay page can be opened, and filing a change request.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

const fixtures = JSON.parse(readFileSync(resolve(import.meta.dirname, 'commercial-fixtures.json'), 'utf8'))
// LIWAN_MOCK_SAVED_CARD=1 serves every subscription with the saved card and auto-renew on, to see that state; unset, no card is saved.
const withSavedCard = subscription => (subscription && process.env.LIWAN_MOCK_SAVED_CARD === '1'
  ? { ...subscription, auto_renew: { enabled: true, consent_at: '2026-10-01T08:00:00.000Z', payment_method: fixtures.savedCard } }
  : subscription)
// The pay page against this stack: LIWAN_MOCK_PAY picks what opening the card form answers. Unset serves a session whose
// publishable key is the stand-in key, which the page renders as a labelled stand-in (the provider is never called).
//   in_progress -> 409 payment_in_progress, unavailable -> 409 card_form_unavailable, expired -> a session that already ended,
//   not_allowed -> 409 auto_renew_not_allowed when the customer asked to save the card.
const PAY_OUTCOME = process.env.LIWAN_MOCK_PAY
// The change request (POST /v1/customer/change-request): LIWAN_MOCK_CHANGE_REQUEST picks the answer. Unset files the request; too_many -> 429
// too_many_requests, no_admin -> 409 admin_login_required. The same key with the same body replays (200), with another body it is a 409.
const CHANGE_REQUEST_OUTCOME = process.env.LIWAN_MOCK_CHANGE_REQUEST
const filedRequests = new Map()
// LIWAN_MOCK_BRANCH_ROOM=1 serves the branches of an agreement that still has a free place; unset, every place is used.
const withBranchRoom = branches => (process.env.LIWAN_MOCK_BRANCH_ROOM === '1' ? { ...branches, places: branches.places_used + 1 } : branches)
// What the customer sees of its agreement (GET /v1/customer/agreement): terms and the flow, never a guide price, a floor, a seller or a draft.
// LIWAN_MOCK_AGREEMENT picks the state: unset -> the agreement in force alone; renewal -> a change that starts on the renewal day beside it;
// above_usage and deferred -> that change while the customer uses more than it allows; first_deal -> an unpaid first deal with nothing in force
// (LIWAN_MOCK_REVIEW=1 puts its transfer under review); preparing -> the same deal paid and being delivered; trial_start -> a first deal whose trial starts
// without a payment, being delivered; refunded -> a first deal whose payment was returned undelivered; change_refunded -> the same of a change beside the
// agreement in force; change -> a change that starts after
// payment, with its open order asking an amount; trial -> an agreement in force while its trial runs; renewal_pay -> the agreement in force with an open
// renewal invoice; active_review -> the same with a transfer under review; ending -> the subscription ends at its period end; none -> neither;
// unavailable -> the read fails (503).
const AGREEMENT_STATE = process.env.LIWAN_MOCK_AGREEMENT
const DAY = 86_400_000
const ago = days => new Date(Date.now() - days * DAY).toISOString()
const RENEWAL_DAY = '2026-12-01'
// A trial ends at an instant, and the contract names its day on the Riyadh calendar: the one day both the notice and the card show.
const TRIAL_END = '2099-01-15T21:00:00.000Z'
const riyadhDay = instant => new Date(Date.parse(instant) + 3 * 3_600_000).toISOString().slice(0, 10)
// What the open invoice and its order total, in each state. The flow, the invoice page and the pay page all read this one figure; none works it out.
const OPEN_MINOR = { first_deal: 250_000, preparing: 250_000, refunded: 250_000, renewal_pay: 150_000, active_review: 150_000, change: 4_000, change_refunded: 4_000 }[AGREEMENT_STATE] ?? 34_500
const OPEN = { currency: 'SAR', exponent: 2, minor: OPEN_MINOR }
const withOpenTotal = invoice => (invoice.id !== 'inv-1' || OPEN_MINOR === invoice.total.minor ? invoice : {
  ...invoice, lines: [{ ...invoice.lines[0], quantity: 1, free_quantity: 0, unit_amount: OPEN, amount: OPEN }], subtotal: OPEN, tax: { ...OPEN, minor: 0 }, total: OPEN,
})
const payOrder = { ...fixtures.payOrder, due_now: OPEN }
// One flow for each case the control plane answers a customer with (the contract's `customerAgreementFlowSchema`).
const flow = over => ({ turn: 'none', since: ago(3), next: 'none', reason: null, on: null, amount: null, order_id: null, invoice_id: null, limit: null, ...over })
// The open invoice of these states with its order: what Pay and the invoice link open.
const ASKED = { amount: OPEN, order_id: payOrder.id, invoice_id: 'inv-1' }
const USERS_LIMIT = { key: 'users.limit', used: 8, agreed: 5, observed_at: ago(0) }
const FLOWS = {
  active: flow({ on: RENEWAL_DAY }),
  pay: flow({ turn: 'customer', next: 'pay', on: '2026-12-08', ...ASKED }),
  under_review: flow({ turn: 'vendor', next: 'wait', reason: 'under_review', since: ago(1), ...ASKED }),
  preparing: flow({ turn: 'vendor', next: 'wait', since: ago(0), ...ASKED }),
  refunded: flow({ turn: 'vendor', next: 'wait', reason: 'refunded', since: ago(1), ...ASKED }),
  scheduled: flow({ next: 'wait', on: RENEWAL_DAY }),
  renewal_pay: flow({ turn: 'customer', next: 'pay', on: '2026-12-08', ...ASKED }),
  active_review: flow({ turn: 'vendor', next: 'wait', reason: 'under_review', since: ago(1), ...ASKED }),
  ending: flow({ reason: 'ending', on: '2026-12-31' }),
  above_usage: flow({ turn: 'customer', next: 'fit_usage', reason: 'above_usage', on: RENEWAL_DAY, limit: USERS_LIMIT }),
  deferred: flow({ turn: 'customer', next: 'fit_usage', reason: 'deferred', on: RENEWAL_DAY, limit: USERS_LIMIT, since: ago(1) }),
}
const agreementTerms = over => ({
  id: '00000000-0000-4000-8000-000000000050', version: 1, status: 'active', issued_at: '2026-10-01T08:00:00.000Z', apps: ['pmo', 'ai', 'hr'], users: 10, storage_mb: 20480, extra_branches: 1,
  ai_allowance_units: null, trial_days: 0, cadence: { unit: 'month', count: 1 }, term_months: 12, end_date: null, recurring_minor: 150000, setup_fee_minor: 0, currency: 'SAR', exponent: 2, starts: 'now', flow: FLOWS.active, ...over,
})
const waiting = over => agreementTerms({ id: '00000000-0000-4000-8000-000000000051', version: 2, status: 'issued', ...over })
const decrease = flowName => ({ active: agreementTerms(), pending: waiting({ starts: 'renewal', users: 5, recurring_minor: 120000, flow: FLOWS[flowName] }) })
const firstDeal = flowName => ({ active: null, pending: waiting({ version: 1, setup_fee_minor: 100000, flow: FLOWS[flowName] }) })
const agreementAnswer = () => ({
  renewal: decrease('scheduled'), above_usage: decrease('above_usage'), deferred: decrease('deferred'),
  first_deal: firstDeal(process.env.LIWAN_MOCK_REVIEW === '1' ? 'under_review' : 'pay'), preparing: firstDeal('preparing'), refunded: firstDeal('refunded'),
  trial_start: { active: null, pending: waiting({ version: 1, trial_days: 14, flow: flow({ turn: 'vendor', next: 'wait', since: ago(0), amount: { ...OPEN, minor: 0 }, order_id: payOrder.id }) }) },
  change: { active: agreementTerms(), pending: waiting({ recurring_minor: 180000, flow: FLOWS.pay }) },
  change_refunded: { active: agreementTerms(), pending: waiting({ recurring_minor: 180000, flow: FLOWS.refunded }) },
  trial: { active: agreementTerms({ trial_days: 14, flow: flow({ on: riyadhDay(TRIAL_END) }) }), pending: null },
  renewal_pay: { active: agreementTerms({ flow: FLOWS.renewal_pay }), pending: null },
  active_review: { active: agreementTerms({ flow: FLOWS.active_review }), pending: null },
  ending: { active: agreementTerms({ flow: FLOWS.ending }), pending: null },
  none: { active: null, pending: null },
})[AGREEMENT_STATE] ?? { active: agreementTerms(), pending: null }
// A first deal has no running subscription yet: the stub serves it as one awaiting its first payment.
const withAgreementState = subscription => {
  if (!subscription) return subscription
  if (AGREEMENT_STATE === 'first_deal' || AGREEMENT_STATE === 'trial_start') return { ...subscription, state: 'pending', current_period: null, applied: null, target: null, renewal_at: null }
  if (AGREEMENT_STATE === 'preparing') return { ...subscription, state: 'pending', current_period: null, applied: null, target: null, renewal_at: null, pending_order: { ...payOrder, customer_id: subscription.customer_id, subscription_id: subscription.id, payment_state: 'paid', fulfillment_state: 'queued' } }
  if (AGREEMENT_STATE === 'refunded' || AGREEMENT_STATE === 'change_refunded') {
    const pending_order = { ...payOrder, customer_id: subscription.customer_id, subscription_id: subscription.id, payment_state: 'refunded' }
    return AGREEMENT_STATE === 'refunded' ? { ...subscription, state: 'pending', current_period: null, applied: null, target: null, renewal_at: null, pending_order: { ...pending_order, fulfillment_state: 'failed' } }
      : { ...subscription, pending_order: { ...pending_order, kind: 'change', fulfillment_state: 'applying' } }
  }
  if (AGREEMENT_STATE === 'trial') return { ...subscription, state: 'trialing', trial_ends_at: TRIAL_END }
  if (AGREEMENT_STATE === 'change') return { ...subscription, pending_order: { ...payOrder, customer_id: subscription.customer_id, subscription_id: subscription.id, kind: 'change' } }
  return subscription
}
// The usage the warning speaks of: more users than the waiting agreement allows, and the same figure in the usage section.
const withAgreementUsage = usage => (['above_usage', 'deferred'].includes(AGREEMENT_STATE) ? { ...usage, metrics: usage.metrics.map(metric => (metric.key === 'users' ? { ...metric, used: USERS_LIMIT.used } : metric)) } : usage)
const NO_INVOICES = ['trial', 'preparing', 'trial_start', 'ending', 'refunded', 'change_refunded'].includes(AGREEMENT_STATE)

// The AI top-up (GET and POST /v1/customer/ai-topups): LIWAN_MOCK_TOPUP picks the refusal of the POST. Unset places the order; the same key and body replay it (200), another body is a 409.
//   not_offered -> 422 ai_topup_amount_not_offered, limit -> 422 ai_balance_limit_exceeded, pending -> 409 subscription_change_pending, revision -> 409 revision_conflict, suspended -> 409 subscription_suspended.
const TOPUP_REFUSAL = { not_offered: [422, 'ai_topup_amount_not_offered'], limit: [422, 'ai_balance_limit_exceeded'], pending: [409, 'subscription_change_pending'], revision: [409, 'revision_conflict'], suspended: [409, 'subscription_suspended'] }[process.env.LIWAN_MOCK_TOPUP ?? '']
const topupCatalog = { currency: 'SAR', exponent: 2, amounts_minor: [5000, 10000, 25000, 50000], minimum_minor: 5000, usd_rate: '3.75' }
const topupOrders = new Map()
const topupByKey = new Map()
// LIWAN_MOCK_REVIEW=1: a receipt the sales team recorded for the open invoice waits for finance, so the transfer details say `transfer_under_review`.
const UNDER_REVIEW = process.env.LIWAN_MOCK_REVIEW === '1' || AGREEMENT_STATE === 'active_review'
const json = (res, status, body) => { res.writeHead(status, { 'content-type': 'application/json' }); res.end(JSON.stringify(body)) }
const notFound = res => json(res, 404, { code: 'not_found', message: 'Not found' })
const byId = (collection, id) => collection.items.find(item => item.id === id)

function customer(res, path) {
  const rest = path.replace('/v1/customer/', '')
  if (rest === 'subscription') return json(res, 200, withAgreementState(withSavedCard(fixtures.subscription)))
  if (rest === 'agreement') return AGREEMENT_STATE === 'unavailable' ? json(res, 503, { code: 'unavailable', message: 'The agreement could not be read' }) : json(res, 200, agreementAnswer())
  if (rest === 'ai-topups') return json(res, 200, topupCatalog)
  if (rest === 'usage') return json(res, 200, withAgreementUsage(fixtures.usage))
  if (rest === 'branches') return json(res, 200, withBranchRoom(fixtures.branches))
  if (rest === 'invoices') return NO_INVOICES ? json(res, 200, { items: [], total: 0 }) : json(res, 200, { items: fixtures.invoices.items.map(withOpenTotal), total: fixtures.invoices.total })
  const transfer = /^invoices\/([^/]+)\/bank-transfer$/.exec(rest)
  if (transfer) {
    const open = byId({ items: fixtures.invoices.items.map(withOpenTotal) }, decodeURIComponent(transfer[1]))
    return open ? json(res, 200, { invoice_id: open.id, status: open.status, reference: open.number ?? open.id, amount_minor: open.total.minor, currency: open.total.currency, exponent: open.total.exponent,
      bank: { account_name: 'شركة ليوان', account_number: '1234567890', iban: 'SA4420000001234567891234', instructions_ar: 'اكتب رقم الفاتورة في خانة الملاحظات.', instructions_en: 'Write the invoice number in the notes.' },
      claim: null, transfer_under_review: UNDER_REVIEW && open.status === 'issued' }) : notFound(res)
  }
  const invoice = /^invoices\/(.+)$/.exec(rest)
  if (invoice) { const found = byId({ items: fixtures.invoices.items.map(withOpenTotal) }, decodeURIComponent(invoice[1])); return found ? json(res, 200, found) : notFound(res) }
  // The stub keeps one payable order for the pay page; any other order answers like one that is not the customer's.
  const order = /^orders\/([^/]+)$/.exec(rest)
  if (order) {
    const id = decodeURIComponent(order[1])
    if (topupOrders.has(id)) return json(res, 200, topupOrders.get(id))
    return id === payOrder.id ? json(res, 200, payOrder) : notFound(res)
  }
  return json(res, 501, { code: 'not_implemented', message: 'The stub control plane is read-only' })
}

function openFormSession(res, saveCard) {
  if (PAY_OUTCOME === 'in_progress') return json(res, 409, { code: 'payment_in_progress', message: 'A payment is in progress' })
  if (PAY_OUTCOME === 'unavailable') return json(res, 409, { code: 'card_form_unavailable', message: 'The card form is unavailable' })
  if (PAY_OUTCOME === 'not_allowed' && saveCard) return json(res, 409, { code: 'auto_renew_not_allowed', message: 'Automatic renewal is not available' })
  return json(res, 201, PAY_OUTCOME === 'expired' ? { ...fixtures.payFormSession, expires_at: '2020-01-01T00:00:00.000Z' } : fixtures.payFormSession)
}

function fileChangeRequest(res, raw) {
  let body
  try { body = JSON.parse(raw || '{}') } catch { return json(res, 422, { code: 'invalid', message: 'Invalid JSON' }) }
  if (typeof body.idempotency_key !== 'string' || !Array.isArray(body.topics) || !body.topics.length || typeof body.message !== 'string' || !body.message.trim()) return json(res, 422, { code: 'invalid', message: 'Invalid request' })
  if (CHANGE_REQUEST_OUTCOME === 'too_many') return json(res, 429, { code: 'too_many_requests', message: 'Too many open requests' })
  if (CHANGE_REQUEST_OUTCOME === 'no_admin') return json(res, 409, { code: 'admin_login_required', message: 'The customer has no administrator login' })
  const { idempotency_key: key, ...content } = body
  const digest = JSON.stringify(content)
  const filed = filedRequests.get(key)
  if (filed) return filed.digest === digest ? json(res, 200, filed.receipt) : json(res, 409, { code: 'idempotency_conflict', message: 'The key was used with another body' })
  const receipt = { id: `00000000-0000-4000-8000-${String(filedRequests.size + 1).padStart(12, '0')}`, status: 'new', created_at: new Date().toISOString() }
  filedRequests.set(key, { digest, receipt })
  return json(res, 201, receipt)
}

function orderTopup(res, raw) {
  let body
  try { body = JSON.parse(raw || '{}') } catch { return json(res, 422, { code: 'invalid', message: 'Invalid JSON' }) }
  const key = body.idempotency_key
  if (typeof key !== 'string' || !/^[0-9a-f-]{36}$/.test(key) || !Number.isInteger(body.amount_minor) || !Number.isInteger(body.expected_subscription_revision)) return json(res, 422, { code: 'invalid', message: 'Invalid request' })
  const decision = JSON.stringify(body.amount_minor)
  const placed = topupByKey.get(key)
  if (placed) return placed.decision === decision ? json(res, 200, { order: placed.order, replay: true }) : json(res, 409, { code: 'idempotency_conflict', message: 'The key was used for another decision' })
  if (TOPUP_REFUSAL) return json(res, TOPUP_REFUSAL[0], { code: TOPUP_REFUSAL[1], message: 'Refused' })
  if (!topupCatalog.amounts_minor.includes(body.amount_minor)) return json(res, 422, { code: 'ai_topup_amount_not_offered', message: 'This amount is not offered' })
  if (body.expected_subscription_revision !== fixtures.subscription.revision) return json(res, 409, { code: 'revision_conflict', message: 'The subscription moved' })
  const order = { id: `order-topup-${topupOrders.size + 1}`, kind: 'ai_topup', payment_state: 'awaiting_payment', fulfillment_state: 'not_started', cancelled: false, customer_cancellable: true, due_now: { minor: body.amount_minor, currency: 'SAR', exponent: 2 }, created_at: new Date().toISOString() }
  topupOrders.set(order.id, order); topupByKey.set(key, { decision, order })
  return json(res, 201, { order, replay: false })
}

/** Answers a customer commercial request and returns true; any other path is not this stub's and returns false. */
export function handleCommercial(req, res, url) {
  if (!url.pathname.startsWith('/v1/customer/')) return false
  const attempt = /^\/v1\/customer\/orders\/([^/]+)\/payment-attempts$/.exec(url.pathname)
  if (req.method === 'POST' && attempt && decodeURIComponent(attempt[1]) === fixtures.payOrder.id) {
    let raw = ''
    req.on('data', chunk => { raw += chunk })
    req.on('end', () => { try { openFormSession(res, JSON.parse(raw || '{}').save_card === true) } catch { json(res, 422, { code: 'invalid', message: 'Invalid JSON' }) } })
    return true
  }
  if (req.method === 'POST' && url.pathname === '/v1/customer/change-request') {
    let raw = ''
    req.on('data', chunk => { raw += chunk })
    req.on('end', () => fileChangeRequest(res, raw))
    return true
  }
  if (req.method === 'POST' && url.pathname === '/v1/customer/ai-topups') {
    let raw = ''
    req.on('data', chunk => { raw += chunk })
    req.on('end', () => orderTopup(res, raw))
    return true
  }
  if (req.method !== 'GET') return json(res, 501, { code: 'not_implemented', message: 'read-only' }), true
  customer(res, url.pathname)
  return true
}
