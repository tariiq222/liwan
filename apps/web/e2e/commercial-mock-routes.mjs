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
// What the customer sees of its agreement (GET /v1/customer/agreement): terms only, never a guide price, a floor, a seller or a draft.
// LIWAN_MOCK_AGREEMENT picks the state: unset -> the agreement in force alone; renewal -> a change that starts on the renewal day beside it;
// first_deal -> an unpaid first deal with nothing in force (its first invoice is open, LIWAN_MOCK_REVIEW=1 puts a transfer under review);
// change -> a change that starts after payment, beside the agreement in force, with its open order asking an amount;
// first_deal_trial -> the same deal while its trial still runs, so no invoice is issued yet; none -> neither; unavailable -> the read fails (503).
const AGREEMENT_STATE = process.env.LIWAN_MOCK_AGREEMENT
const agreementTerms = over => ({
  id: '00000000-0000-4000-8000-000000000050', version: 1, status: 'active', issued_at: '2026-10-01T08:00:00.000Z', apps: ['pmo', 'ai', 'hr'], users: 10, storage_mb: 20480, extra_branches: 1,
  ai_allowance_units: null, trial_days: 0, cadence: { unit: 'month', count: 1 }, term_months: 12, end_date: null, recurring_minor: 150000, setup_fee_minor: 0, currency: 'SAR', exponent: 2, starts: 'now', ...over,
})
const waiting = over => agreementTerms({ id: '00000000-0000-4000-8000-000000000051', version: 2, status: 'issued', ...over })
const agreementAnswer = () => ({
  renewal: { active: agreementTerms(), pending: waiting({ starts: 'renewal', users: 15, recurring_minor: 210000 }) },
  first_deal: { active: null, pending: waiting({ version: 1, setup_fee_minor: 100000 }) },
  change: { active: agreementTerms(), pending: waiting({ recurring_minor: 180000 }) },
  first_deal_trial: { active: null, pending: waiting({ version: 1, setup_fee_minor: 100000 }) },
  none: { active: null, pending: null },
})[AGREEMENT_STATE] ?? { active: agreementTerms(), pending: null }
// The first deal has no running subscription yet: the stub serves it as one awaiting its first payment.
const withAgreementState = subscription => {
  if (!subscription) return subscription
  if (AGREEMENT_STATE === 'first_deal') return { ...subscription, state: 'pending', current_period: null, applied: null, target: null, renewal_at: null }
  if (AGREEMENT_STATE === 'first_deal_trial') return { ...subscription, state: 'trialing', current_period: null, applied: null, target: null, renewal_at: null, trial_ends_at: '2099-01-15T21:00:00.000Z' }
  if (AGREEMENT_STATE === 'change') return { ...subscription, pending_order: { ...fixtures.payOrder, customer_id: subscription.customer_id, subscription_id: subscription.id, kind: 'change', due_now: { currency: 'SAR', exponent: 2, minor: 4000 } } }
  return subscription
}
const TRIAL_RUNNING = AGREEMENT_STATE === 'first_deal_trial'
// The AI top-up (GET and POST /v1/customer/ai-topups): LIWAN_MOCK_TOPUP picks the refusal of the POST. Unset places the order; the same key and body replay it (200), another body is a 409.
//   not_offered -> 422 ai_topup_amount_not_offered, limit -> 422 ai_balance_limit_exceeded, pending -> 409 subscription_change_pending, revision -> 409 revision_conflict, suspended -> 409 subscription_suspended.
const TOPUP_REFUSAL = { not_offered: [422, 'ai_topup_amount_not_offered'], limit: [422, 'ai_balance_limit_exceeded'], pending: [409, 'subscription_change_pending'], revision: [409, 'revision_conflict'], suspended: [409, 'subscription_suspended'] }[process.env.LIWAN_MOCK_TOPUP ?? '']
const topupCatalog = { currency: 'SAR', exponent: 2, amounts_minor: [5000, 10000, 25000, 50000], minimum_minor: 5000, usd_rate: '3.75' }
const topupOrders = new Map()
const topupByKey = new Map()
// LIWAN_MOCK_REVIEW=1: a receipt the sales team recorded for the open invoice waits for finance, so the transfer details say `transfer_under_review`.
const UNDER_REVIEW = process.env.LIWAN_MOCK_REVIEW === '1'
const json = (res, status, body) => { res.writeHead(status, { 'content-type': 'application/json' }); res.end(JSON.stringify(body)) }
const notFound = res => json(res, 404, { code: 'not_found', message: 'Not found' })
const byId = (collection, id) => collection.items.find(item => item.id === id)

function customer(res, path) {
  const rest = path.replace('/v1/customer/', '')
  if (rest === 'subscription') return json(res, 200, withAgreementState(withSavedCard(fixtures.subscription)))
  if (rest === 'agreement') return AGREEMENT_STATE === 'unavailable' ? json(res, 503, { code: 'unavailable', message: 'The agreement could not be read' }) : json(res, 200, agreementAnswer())
  if (rest === 'ai-topups') return json(res, 200, topupCatalog)
  if (rest === 'usage') return json(res, 200, fixtures.usage)
  if (rest === 'branches') return json(res, 200, withBranchRoom(fixtures.branches))
  if (rest === 'invoices') return TRIAL_RUNNING ? json(res, 200, { items: [], total: 0 }) : json(res, 200, { items: fixtures.invoices.items, total: fixtures.invoices.total })
  const transfer = /^invoices\/([^/]+)\/bank-transfer$/.exec(rest)
  if (transfer) {
    const open = byId(fixtures.invoices, decodeURIComponent(transfer[1]))
    return open ? json(res, 200, { invoice_id: open.id, status: open.status, reference: open.number ?? open.id, amount_minor: open.total.minor, currency: open.total.currency, exponent: open.total.exponent,
      bank: { account_name: 'شركة ليوان', account_number: '1234567890', iban: 'SA4420000001234567891234', instructions_ar: 'اكتب رقم الفاتورة في خانة الملاحظات.', instructions_en: 'Write the invoice number in the notes.' },
      claim: null, transfer_under_review: UNDER_REVIEW && open.status === 'issued' }) : notFound(res)
  }
  const invoice = /^invoices\/(.+)$/.exec(rest)
  if (invoice) return byId(fixtures.invoices, decodeURIComponent(invoice[1])) ? json(res, 200, byId(fixtures.invoices, decodeURIComponent(invoice[1]))) : notFound(res)
  // The stub keeps one payable order for the pay page; any other order answers like one that is not the customer's.
  const order = /^orders\/([^/]+)$/.exec(rest)
  if (order) {
    const id = decodeURIComponent(order[1])
    if (topupOrders.has(id)) return json(res, 200, topupOrders.get(id))
    return id === fixtures.payOrder.id ? json(res, 200, fixtures.payOrder) : notFound(res)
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
