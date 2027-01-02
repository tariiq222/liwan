// Part of the isolated UI mock stack: the payments routes of liwan_payments. One in-memory gateway that follows the
// server's rules, so the settings page can be exercised end to end: keys are write-only, a gateway that is on is checked
// inside every change, and a change the check refuses saves nothing. A secret key containing "reject" is refused by the
// gateway; one containing "nomethods" leaves the gateway account without a payment method LiwanOS needs.
// The orders settings (`/api/v1/payments/settings`, capability `payments.settings.manage`) are one in-memory record with
// a revision: a save carries the revision it was made from and a stale one answers 409 `conflict`.
// The payment link route and the public pay routes (no session) serve a fixed set of documents whose access token is
// `tok-<id>`. Invoices: 2 payable, 3 payable in part (its start is refused as `payment_unavailable`), 4 paid,
// 6 processing, 8 not payable, 9 payable but with no payment method (the tenant has no live gateway), 10 answers 429
// (the service is busy). Online orders (their own id space): 21 payable, 22 payable with a deposit, 23 paid,
// 24 processing, 25 not payable (cancelled or expired), 26 payable with no payment method, 27 payable and untaxed. A draft invoice (1), any other
// id or a wrong token answers 404 `not_found`, like any invalid link. Only a live gateway takes a payment link: test
// mode answers 422 `no_gateway`.
// Statement 3 (token `tok-3`) is one customer's portal: a payable overdue invoice 2, an invoice 3 its credit covers, a
// paid invoice 4, one payment, one saved card (5) and a gateway that saves new ones. The customer's credit of 4,905 is
// taken off invoices 3 (3,000) and 2 (1,905); its invoice pages answer the invoices above less that credit. Staff read, issue,
// replace and withdraw any customer's link at `/api/v1/payments/statements/<customer id>`.
// Staff read the online orders at `/api/v1/payments/orders[/<id>]` (`payments.orders.read`) and record a refund made in
// the gateway at `/<id>/refunds` (`payments.refund`); a recorded refund stays on the order until the reset. Orders: 101
// open and unpaid, 102 paid and standing, 103 cancelled with money due (whole amount only), 104 cancelled with money due
// (partial refunds), 105 needs attention, 106 in OMR with money due, 107 processing, 108-125 paid ones for page 2.
import { capabilitiesForRequest } from './mock-capabilities.mjs'

export const PAYMENTS_MANAGE = 'payments.providers.manage'
export const PAYMENTS_SETTINGS_MANAGE = 'payments.settings.manage'
export const PAYMENTS_LINKS_MANAGE = 'payments.links.manage'
export const PAYMENTS_ORDERS_READ = 'payments.orders.read'
export const PAYMENTS_REFUND = 'payments.refund'

const CREDENTIAL_FIELDS = ['paymob_public_key', 'paymob_secret_key', 'paymob_hmac_key', 'paymob_api_key']
const STATES = ['disabled', 'test', 'enabled']
const COUNTRIES = ['SA', 'AE', 'OM', 'EG']
const MAX_CREDENTIAL_LENGTH = 512
const METHODS = ['card', 'mada', 'apple_pay']
const LIST_PATH = '/api/v1/payments/providers'
const RESET_PATH = '/api/v1/__mock/reset-payments'

const freshProvider = () => ({ id: 7, code: 'paymob', name: 'Paymob', state: 'disabled', accountCountry: 'SA', keys: {}, methods: [] })
let provider = freshProvider()

const isConfigured = candidate => CREDENTIAL_FIELDS.every(field => candidate.keys[field])

function dump(candidate) {
  return {
    id: candidate.id,
    code: candidate.code,
    name: candidate.name,
    state: candidate.state,
    credentials: CREDENTIAL_FIELDS.map(field => ({ field, present: Boolean(candidate.keys[field]) })),
    configured: isConfigured(candidate),
    methods: candidate.methods,
    account_country: candidate.accountCountry,
    account_country_options: COUNTRIES,
  }
}

const refusal = (code, message, field) => ({ status: 422, body: { code, message, ...(field ? { field } : {}) } })

/** The gateway check of a candidate: its outcome, or a refusal body when the gateway cannot be reached or rejects the keys. */
function gatewayCheck(candidate) {
  const secret = candidate.keys.paymob_secret_key ?? ''
  if (secret.includes('reject')) return { failure: refusal('provider_sync_failed', 'the gateway refused the keys') }
  return { status: secret.includes('nomethods') ? 'methods_missing' : 'synced' }
}

function notConfigured(candidate) {
  const missing = CREDENTIAL_FIELDS.find(field => !candidate.keys[field])
  return refusal('provider_not_configured', 'enter every credential first', `credentials.${missing}`)
}

function parseCredentials(credentials) {
  if (!credentials || typeof credentials !== 'object' || Array.isArray(credentials) || !Object.keys(credentials).length) {
    return { failure: refusal('invalid', 'credentials must be a non-empty object', 'credentials') }
  }
  for (const [field, value] of Object.entries(credentials)) {
    if (!CREDENTIAL_FIELDS.includes(field)) return { failure: refusal('unknown_field', `credential ${field} is not accepted`, `credentials.${field}`) }
    if (typeof value !== 'string' || !value.trim() || value.length > MAX_CREDENTIAL_LENGTH) {
      return { failure: refusal('invalid', 'a credential is a non-empty text', `credentials.${field}`) }
    }
  }
  return { keys: Object.fromEntries(Object.entries(credentials).map(([field, value]) => [field, value.trim()])) }
}

/** Applies a PATCH to a copy and commits it only when the whole change, gateway check included, goes through. */
function update(body) {
  const unknown = Object.keys(body).find(field => !['state', 'credentials', 'account_country'].includes(field))
  if (unknown) return refusal('unknown_field', `field ${unknown} is not writable`, unknown)
  if (!Object.keys(body).length) return refusal('invalid', 'no fields to update')
  const candidate = { ...provider, keys: { ...provider.keys } }
  if ('credentials' in body) {
    const parsed = parseCredentials(body.credentials)
    if (parsed.failure) return parsed.failure
    Object.assign(candidate.keys, parsed.keys)
  }
  if ('account_country' in body) {
    if (!COUNTRIES.includes(body.account_country)) return refusal('invalid', 'account_country is not offered', 'account_country')
    candidate.accountCountry = body.account_country
  }
  if ('state' in body) {
    if (!STATES.includes(body.state)) return refusal('invalid', 'state is not offered', 'state')
    candidate.state = body.state
  }
  if (candidate.state !== 'disabled') {
    if (!isConfigured(candidate)) return notConfigured(candidate)
    const check = gatewayCheck(candidate)
    if (check.failure) return check.failure
    if (check.status === 'methods_missing') return refusal('methods_missing', 'the gateway account lacks a payment method')
    candidate.methods = METHODS
  }
  provider = candidate
  return { status: 200, body: dump(provider) }
}

function sync() {
  if (provider.state === 'disabled') return refusal('provider_disabled', 'turn the gateway on first')
  if (!isConfigured(provider)) return notConfigured(provider)
  const check = gatewayCheck(provider)
  if (check.failure) return check.failure
  provider = { ...provider, methods: check.status === 'synced' ? METHODS : METHODS.slice(0, 1) }
  return { status: 200, body: { provider: dump(provider), status: check.status } }
}

const LINKS_PATH = '/api/v1/payments/links'
const SETTINGS_PATH = '/api/v1/payments/settings'
const PUBLIC_DOCUMENT_PATH = /^\/api\/v1\/public\/payments\/(invoices|orders)\/(\d+)(\/transactions)?$/
const PUBLIC_RETURN_PATH = /^\/api\/v1\/public\/payments\/hooks\/[a-z][a-z0-9_]*\/return$/
const PAYER_OPTIONS = [
  { provider_id: 7, provider: 'paymob', method_id: 11, method: 'card', method_name: 'بطاقة بنكية' },
  { provider_id: 7, provider: 'paymob', method_id: 12, method: 'mada', method_name: 'مدى' },
]
const GATEWAY_URL = 'https://gateway.example/checkout'
const BUSY_INVOICE = 10

const accessToken = id => `tok-${id}`
const receiptOf = (reference, amount) => ({ reference, paid_at: '2026-10-31T10:15:00Z', method: 'mada', method_name: 'مدى', amount })
const payerInvoice = (id, status, extra = {}) => ({
  id,
  merchant: 'ليوان',
  company_contact: { phone: '+966110000000', email: 'billing@liwan.example' },
  company_vat: '300000000000003',
  company_registry: '1010000001',
  number: `INV/2026/${String(id).padStart(4, '0')}`,
  due_date: '2026-10-31',
  currency: 'SAR',
  amount_untaxed: 14700,
  amount_tax: 2205,
  amount_total: 16905,
  tax_applies: true,
  amount_due: status === 'paid' ? 0 : 16905,
  amount_paid: status === 'paid' ? 16905 : 0,
  status,
  receipt: status === 'paid' ? receiptOf(`PAY-INV-${id}`, 16905) : null,
  last_attempt_failed: false,
  options: status === 'payable' ? PAYER_OPTIONS : [],
  ...extra,
})
const PAYER_INVOICES = new Map([
  [2, payerInvoice(2, 'payable')],
  [3, payerInvoice(3, 'payable', { amount_due: 3000, amount_paid: 5000, amount_total: 8000 })],
  [4, payerInvoice(4, 'paid', { amount_due: 0 })],
  [6, payerInvoice(6, 'processing')],
  [8, payerInvoice(8, 'not_payable', { due_date: null })],
  [9, payerInvoice(9, 'payable', { options: [] })],
])

const payerOrder = (id, status, extra = {}) => ({
  id,
  merchant: 'ليوان',
  company_contact: { phone: '+966110000000', email: 'billing@liwan.example' },
  company_vat: '300000000000003',
  company_registry: '1010000001',
  number: `S${String(id).padStart(5, '0')}`,
  expires_at: '2026-10-31T12:30:00Z',
  invoice: status === 'paid' ? 'issued' : null,
  currency: 'SAR',
  amount_untaxed: 14700,
  amount_tax: 2205,
  amount_total: 16905,
  tax_applies: true,
  amount_due: status === 'paid' ? 0 : 16905,
  amount_paid: status === 'paid' ? 16905 : 0,
  status,
  receipt: status === 'paid' ? receiptOf(`PAY-ORD-${id}`, 16905) : null,
  last_attempt_failed: false,
  options: status === 'payable' ? PAYER_OPTIONS : [],
  ...extra,
})
const PAYER_ORDERS = new Map([
  [21, payerOrder(21, 'payable')],
  // A company that is not registered for VAT charges no tax at all: the order carries none and the page shows no tax row.
  [27, payerOrder(27, 'payable', { amount_untaxed: 16905, amount_tax: 0, amount_total: 16905, tax_applies: false, amount_due: 16905 })],
  [22, payerOrder(22, 'payable', { amount_due: 5000 })],
  [23, payerOrder(23, 'paid', { amount_due: 0 })],
  [24, payerOrder(24, 'processing')],
  [25, payerOrder(25, 'not_payable')],
  [26, payerOrder(26, 'payable', { options: [] })],
])
const PAYER_DOCUMENTS = { invoices: PAYER_INVOICES, orders: PAYER_ORDERS }

const notFound = () => ({ status: 404, body: { code: 'not_found', message: 'not found' } })

/** The document the token opens, or a 404 for a wrong id or token (the server never tells them apart). */
function payerDocumentFor(collection, id, token) {
  if (collection === 'invoices' && id === BUSY_INVOICE) return { failure: { status: 429, body: { code: 'rate_limited', message: 'too many requests' } } }
  const document = PAYER_DOCUMENTS[collection].get(id)
  return document && token === accessToken(id) ? { document } : { failure: notFound() }
}

/** The gateway page a started payment sends the browser to: `card` navigates (get), `mada` submits a form (post). */
function startPayment(document, body) {
  if (document.status !== 'payable') return { status: 409, body: { code: 'not_payable', message: 'the document is not payable' } }
  const option = document.options.find(candidate => candidate.provider_id === body.provider_id && candidate.method_id === body.payment_method_id)
  if (!option || document.id === 3) return refusal('payment_unavailable', 'the gateway cannot start this payment')
  const fields = { payment_token: `pt_${document.id}_${option.method}`, reference: document.number }
  return { status: 200, body: { redirect: { method: option.method === 'card' ? 'get' : 'post', url: GATEWAY_URL, fields } } }
}

/** A staff member's request for the pay-by-link address of an invoice. */
function createLink(body) {
  if (!Number.isInteger(body.invoice_id) || body.invoice_id < 1) return refusal('invalid', 'invoice_id must be a positive integer', 'invoice_id')
  const invoice = PAYER_INVOICES.get(body.invoice_id)
  if (!invoice) return notFound()
  if (invoice.status !== 'payable') return { status: 409, body: { code: 'not_payable', message: 'the invoice is not payable' } }
  if (provider.state !== 'enabled') return refusal('no_gateway', 'switch a payment gateway to live first')
  return { status: 200, body: { path: `/pay/invoice/${invoice.id}?access_token=${accessToken(invoice.id)}` } }
}

const STATEMENT_PATH = /^\/api\/v1\/public\/payments\/statements\/(\d+)(\/.*)?$/
const STATEMENT_ID = 3
const SAVED_CARD = { id: 5, brand: 'mada', last_four: '1234' }
const freshCards = () => [SAVED_CARD]
let statementCards = freshCards()
const STATEMENT_CREDIT = 4905
const DEDUCTIONS = new Map([[3, 3000], [2, 1905]])

/**
 * An invoice as the statement answers it: its own pay page, less its part of the customer's credit. One the credit covers
 * after a payment carries the receipt of that payment.
 */
function statementPayable(document) {
  const credit = DEDUCTIONS.get(document.id) ?? 0
  const due = document.amount_due - credit
  const covered = document.status === 'payable' && due === 0
  return { ...document, credit, settleable: covered, amount_due: due, ...(covered ? { status: 'covered', options: [], receipt: receiptOf(`PAY-INV-${document.id}`, document.amount_paid) } : {}) }
}

const statementInvoice = (id, extra = {}) => {
  const { number, due_date, currency, amount_total, credit, amount_due, status } = statementPayable(PAYER_INVOICES.get(id))
  return { id, number, date: '2026-09-01', due_date, currency, amount_total, credit, amount_due, status, overdue: false, ...extra }
}
const STATEMENT_INVOICES = [statementInvoice(4), statementInvoice(3), statementInvoice(2, { overdue: true })]
const STATEMENT_PAYMENTS = [
  { reference: 'PAY/2026/0004', date: '2026-10-05', kind: 'payment', amount: 16905, currency: 'SAR', online: true, invoice_numbers: ['INV/2026/0004'] },
]
const statement = () => ({
  id: STATEMENT_ID, merchant: 'ليوان', company_contact: { phone: '+966110000000', email: 'billing@liwan.example' },
  company_vat: '300000000000003', company_registry: '1010000001', customer_name: 'شركة العميل',
  balances: [{ currency: 'SAR', credit: STATEMENT_CREDIT, amount_due: 15000 }], cards: statementCards, card_provider_id: 7,
})
const page = (items, url) => {
  const offset = Number(url.searchParams.get('offset') ?? 0)
  return { items: items.slice(offset, offset + Number(url.searchParams.get('limit') ?? 20)), total: items.length }
}

/** One answer of the statement portal; a wrong id or token is the same 404 as any invalid link. */
function statementAnswer(method, id, rest, url, body) {
  const token = method === 'GET' ? url.searchParams.get('access_token') : body.access_token
  if (id !== STATEMENT_ID || token !== accessToken(id)) return notFound()
  const invoice = /^\/invoices\/(\d+)(\/transactions|\/settlement)?$/.exec(rest)
  if (invoice) {
    const document = PAYER_INVOICES.get(Number(invoice[1]))
    if (!document) return notFound()
    const payable = statementPayable(document)
    if (invoice[2] === '/settlement') {
      return payable.settleable ? { status: 200, body: { status: 'paid' } } : { status: 409, body: { code: 'credit_unavailable', message: 'the credit cannot close this invoice now' } }
    }
    return invoice[2] ? startPayment(payable, body) : { status: 200, body: payable }
  }
  if (rest === '') return { status: 200, body: statement() }
  if (rest === '/invoices') {
    const items = url.searchParams.get('open') === 'true' ? STATEMENT_INVOICES.filter(item => item.status !== 'paid') : STATEMENT_INVOICES
    return { status: 200, body: page(items, url) }
  }
  if (rest === '/payments') return { status: 200, body: page(STATEMENT_PAYMENTS, url) }
  if (rest === '/card-setups') {
    return { status: 200, body: { provider_id: 7, publishable_key: 'pk_test', callback_url: 'https://tenant.example/pay/cards/return', state: 'ab.1', metadata: { liwan_setup: 'ab.1' } } }
  }
  if (rest === '/cards') {
    statementCards = [...freshCards(), { id: 6, brand: 'visa', last_four: '4242' }]
    return { status: 200, body: { card: statementCards[1] } }
  }
  const remove = /^\/cards\/(\d+)\/remove$/.exec(rest)
  if (remove && statementCards.some(card => card.id === Number(remove[1]))) {
    statementCards = statementCards.filter(card => card.id !== Number(remove[1]))
    return { status: 200, body: { removed: true } }
  }
  return notFound()
}

const STAFF_STATEMENT_PATH = /^\/api\/v1\/payments\/statements\/(\d+)(\/rotate)?$/
const statementLinks = new Map()

function staffStatement(method, customerId, rotate) {
  if (method === 'DELETE') statementLinks.delete(customerId)
  else if (method === 'POST' && (rotate || !statementLinks.has(customerId))) {
    statementLinks.set(customerId, { issued_at: '2026-10-31T10:15:00Z', path: `/pay/statement/${STATEMENT_ID}?access_token=${accessToken(STATEMENT_ID)}` })
  }
  return { status: 200, body: { customer_id: customerId, ...(statementLinks.get(customerId) ?? { issued_at: null, path: null }), can_issue: true } }
}

/** Answers the public payer routes (no session) and returns true; any other path returns false. */
export async function handlePublicPayments(req, res, path, url, { json, readBody }) {
  if (PUBLIC_RETURN_PATH.test(path)) {
    json(res, 200, {})
    return true
  }
  const portal = STATEMENT_PATH.exec(path)
  if (portal) {
    let body = {}
    if (req.method === 'POST') {
      try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    }
    const answer = statementAnswer(req.method, Number(portal[1]), portal[2] ?? '', url, body)
    json(res, answer.status, answer.body)
    return true
  }
  const route = PUBLIC_DOCUMENT_PATH.exec(path)
  if (!route) return false
  const [, collection, rawId, transactions] = route
  const id = Number(rawId)
  if (!transactions && req.method === 'GET') {
    const found = payerDocumentFor(collection, id, url.searchParams.get('access_token'))
    const answer = found.failure ?? { status: 200, body: found.document }
    json(res, answer.status, answer.body)
    return true
  }
  if (transactions && req.method === 'POST') {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    const found = payerDocumentFor(collection, id, body.access_token)
    const answer = found.failure ?? startPayment(found.document, body)
    json(res, answer.status, answer.body)
    return true
  }
  return false
}

const EXPIRY_MINUTES = { min: 5, max: 1440 }
const SETTINGS_FIELDS = ['revision', 'unpaid_order_expiry_minutes', 'invoice_when_paid', 'refund_policy', 'refund_amounts', 'system_admin_links', 'statement_portal', 'statement_cards']
const SETTINGS_CHOICES = { refund_policy: ['full', 'none'], refund_amounts: ['due', 'any'] }
const freshSettings = () => ({ unpaid_order_expiry_minutes: 60, invoice_when_paid: true, refund_policy: 'full', refund_amounts: 'due', system_admin_links: false, statement_portal: true, statement_cards: false, revision: 0 })
let settings = freshSettings()

/** A PATCH of the orders settings: validated first, then refused as stale when its revision is not the saved one. */
function updateSettings(body) {
  const unknown = Object.keys(body).find(field => !SETTINGS_FIELDS.includes(field))
  if (unknown) return refusal('unknown_field', `field ${unknown} is not writable`, unknown)
  if (!Number.isInteger(body.revision) || body.revision < 0) return refusal('invalid', 'revision is required', 'revision')
  const minutes = body.unpaid_order_expiry_minutes
  if ('unpaid_order_expiry_minutes' in body && !(Number.isInteger(minutes) && minutes >= EXPIRY_MINUTES.min && minutes <= EXPIRY_MINUTES.max)) {
    return refusal('invalid', `unpaid_order_expiry_minutes must be whole minutes from ${EXPIRY_MINUTES.min} to ${EXPIRY_MINUTES.max}`, 'unpaid_order_expiry_minutes')
  }
  if ('invoice_when_paid' in body && typeof body.invoice_when_paid !== 'boolean') return refusal('invalid', 'invoice_when_paid must be true or false', 'invoice_when_paid')
  const badChoice = Object.keys(SETTINGS_CHOICES).find(field => field in body && !SETTINGS_CHOICES[field].includes(body[field]))
  if (badChoice) return refusal('invalid', `${badChoice} must be one of ${SETTINGS_CHOICES[badChoice].join(', ')}`, badChoice)
  if (body.revision !== settings.revision) return { status: 409, body: { code: 'conflict', message: 'the settings changed; reload and try again' } }
  const changes = { ...body }
  delete changes.revision
  settings = { ...settings, ...changes, revision: settings.revision + 1 }
  return { status: 200, body: settings }
}

async function handleSettings(req, res, { json, readBody }) {
  if (!capabilitiesForRequest(req.headers.cookie, [PAYMENTS_SETTINGS_MANAGE]).includes(PAYMENTS_SETTINGS_MANAGE)) {
    json(res, 403, { code: 'forbidden', message: 'forbidden' })
    return true
  }
  if (req.method === 'GET') {
    json(res, 200, settings)
    return true
  }
  if (req.method === 'PATCH') {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    const result = updateSettings(body)
    json(res, result.status, result.body)
    return true
  }
  return false
}

const ORDERS_PATH = '/api/v1/payments/orders'
const ORDER_ROUTE = /^\/api\/v1\/payments\/orders\/(\d+)(\/refunds)?$/
const ORDER_STATE_FILTERS = ['open', 'confirmed', 'cancelled']
const ORDER_FLAGS = { true: true, false: false }
const REFUND_FIELDS = ['amount', 'reference']
const MAX_REFERENCE_LENGTH = 128
const DEFAULT_PAGE_LIMIT = 50
const MAX_PAGE_LIMIT = 200
const CURRENCY_DECIMALS = { OMR: 3 }

/** An amount in the minor units of its currency, so amounts compare as the server's currency does. */
const minorUnits = (amount, currency) => Math.round(amount * 10 ** (CURRENCY_DECIMALS[currency] ?? 2))
const roundAmount = (amount, currency) => minorUnits(amount, currency) / 10 ** (CURRENCY_DECIMALS[currency] ?? 2)

const orderDate = daysAgo => new Date(Date.UTC(2026, 11, 30, 9) - daysAgo * 86_400_000).toISOString()

const move = (id, kind, amount, state = 'done') => ({ id, kind, state, amount, provider: 'Paymob', reference: `PMB-${id}`, date: orderDate(0) })

/** One stored order; `state` is the server's order state by its filter name and is not part of any answer. */
const staffOrder = (id, fields) => ({
  id,
  number: `S${String(id).padStart(5, '0')}`,
  customer: 'شركة العميل',
  date: orderDate(id - 101),
  currency: 'SAR',
  state: 'confirmed',
  status: 'paid',
  needs_attention: false,
  amount_total: 1150,
  expires_at: null,
  partial_refunds: false,
  lines: [{ name: 'خدمة استشارية', quantity: 1, amount: fields.amount_total ?? 1150 }],
  transactions: [move(id * 10, 'payment', fields.amount_total ?? 1150)],
  ...fields,
})

const freshOrders = () => new Map([
  staffOrder(101, { state: 'open', status: 'payable', expires_at: '2026-12-31T12:00:00Z', transactions: [] }),
  staffOrder(102, { customer: 'مؤسسة النخيل' }),
  staffOrder(103, { state: 'cancelled', status: 'cancelled' }),
  staffOrder(104, { state: 'cancelled', status: 'cancelled', amount_total: 800, partial_refunds: true }),
  staffOrder(105, { state: 'open', status: 'under_review', needs_attention: true, expires_at: '2026-12-31T12:00:00Z' }),
  staffOrder(106, { state: 'cancelled', status: 'cancelled', currency: 'OMR', amount_total: 23.625, partial_refunds: true }),
  staffOrder(107, { state: 'open', status: 'processing', expires_at: '2026-12-31T12:00:00Z', transactions: [move(1070, 'payment', 1150, 'pending')] }),
  ...Array.from({ length: 18 }, (_, index) => staffOrder(108 + index, {})),
].map(order => [order.id, order]))
let orders = freshOrders()

const doneSum = (order, kind) => order.transactions
  .filter(tx => tx.kind === kind && tx.state === 'done')
  .reduce((sum, tx) => sum + tx.amount, 0)

/** The payment facts the server derives from the money moves: a standing order keeps its total, a cancelled one nothing. */
function orderItem(order) {
  const cancelled = order.state === 'cancelled'
  const received = roundAmount(doneSum(order, 'payment') - doneSum(order, 'refund'), order.currency)
  const { id, number, customer, date, status, needs_attention, currency, amount_total, expires_at } = order
  return {
    id, number, customer, date, status, needs_attention, currency, amount_total,
    amount_due: cancelled ? 0 : Math.max(roundAmount(amount_total - received, currency), 0),
    amount_received: received,
    amount_to_refund: Math.max(roundAmount(received - (cancelled ? 0 : amount_total), currency), 0),
    expires_at,
  }
}

const orderDetail = order => ({
  ...orderItem(order),
  lines: order.lines,
  transactions: order.transactions.map(({ id, kind, state, amount, provider, reference, date }) => ({ id, kind, state, amount, provider, reference, date })),
  partial_refunds: order.partial_refunds,
})

const invalidQuery = (field, message) => refusal('invalid', message, field)

/** The staff list: the server's filters and paging, newest first. A query key it does not read is ignored. */
function orderList(query) {
  const filters = {}
  for (const field of ['refund_due', 'needs_attention']) {
    if (!query.has(field)) continue
    if (!Object.hasOwn(ORDER_FLAGS, query.get(field))) return invalidQuery(field, 'must be true or false')
    filters[field] = ORDER_FLAGS[query.get(field)]
  }
  const state = query.get('state')
  if (state !== null && !ORDER_STATE_FILTERS.includes(state)) return invalidQuery('state', `must be one of ${ORDER_STATE_FILTERS.join(', ')}`)
  for (const field of ['limit', 'offset']) {
    if (query.has(field) && !/^\d+$/.test(query.get(field))) return invalidQuery(field, 'limit and offset must be non-negative integers')
  }
  const limit = Math.min(Number(query.get('limit') ?? 0) || DEFAULT_PAGE_LIMIT, MAX_PAGE_LIMIT)
  const offset = Number(query.get('offset') ?? 0)
  const items = [...orders.values()]
    .filter(order => state === null || order.state === state)
    .sort((a, b) => b.date.localeCompare(a.date) || b.id - a.id)
    .map(orderItem)
    .filter(item => (filters.refund_due === undefined || (item.amount_to_refund > 0) === filters.refund_due)
      && (filters.needs_attention === undefined || item.needs_attention === filters.needs_attention))
  return { status: 200, body: { items: items.slice(offset, offset + limit), total: items.length } }
}

function parseRefund(body) {
  const unknown = Object.keys(body).filter(field => !REFUND_FIELDS.includes(field)).sort()[0]
  if (unknown) return { failure: refusal('invalid', 'field is not writable', unknown) }
  const { amount, reference } = body
  if (typeof amount !== 'number' || !Number.isFinite(amount) || amount <= 0) return { failure: refusal('invalid', 'must be a positive amount', 'amount') }
  if (typeof reference !== 'string' || !reference.trim() || reference.length > MAX_REFERENCE_LENGTH) {
    return { failure: refusal('invalid', `must be the gateway refund reference, at most ${MAX_REFERENCE_LENGTH} characters`, 'reference') }
  }
  return { amount, reference: reference.trim() }
}

/** Records a refund of a parsed body on `order`: an exact replay first, then the amount due and the partial rule. */
function recordRefund(order, { amount, reference }) {
  const units = value => minorUnits(value, order.currency)
  const replay = order.transactions.some(tx => tx.kind === 'refund' && tx.reference === reference && units(tx.refundOf) === units(amount))
  if (replay) return { status: 409, body: { code: 'conflict', message: 'this refund is already recorded' } }
  const due = orderItem(order).amount_to_refund
  if (units(amount) <= 0 || units(amount) > units(due)) return refusal('invalid', 'a refund is more than zero and at most the amount due', 'amount')
  if (!order.partial_refunds && units(amount) !== units(due)) return refusal('invalid', 'the refund rules ask for the whole amount due at once', 'amount')
  const id = Math.max(...order.transactions.map(tx => tx.id)) + 1
  const refund = { ...move(id, 'refund', roundAmount(amount, order.currency)), reference, date: new Date().toISOString(), refundOf: amount }
  orders.set(order.id, { ...order, transactions: [...order.transactions, refund] })
  return { status: 200, body: orderDetail(orders.get(order.id)) }
}

/** The staff order routes; a wrong method is not answered here. */
async function handleOrders(req, res, route, { json, readBody }) {
  const [, rawId, refunds] = route
  if (req.method !== (refunds ? 'POST' : 'GET')) return false
  const granted = capabilitiesForRequest(req.headers.cookie, [PAYMENTS_ORDERS_READ, PAYMENTS_REFUND])
  const forbidden = { status: 403, body: { code: 'forbidden', message: 'forbidden' } }
  const answer = () => orders.has(Number(rawId)) ? { order: orders.get(Number(rawId)) } : { failure: notFound() }
  let result
  if (refunds) {
    if (!granted.includes(PAYMENTS_REFUND)) result = forbidden
    else {
      let body = {}
      try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
      const refund = parseRefund(body)
      const found = answer()
      result = refund.failure ?? (granted.includes(PAYMENTS_ORDERS_READ) ? found.failure ?? recordRefund(found.order, refund) : forbidden)
    }
  } else if (!granted.includes(PAYMENTS_ORDERS_READ)) result = forbidden
  else if (rawId === undefined) result = orderList(new URL(req.url, 'http://mock.local').searchParams)
  else {
    const found = answer()
    result = found.failure ?? { status: 200, body: orderDetail(found.order) }
  }
  json(res, result.status, result.body)
  return true
}

/** Answers a payments request and returns true; any other path is not this stub's and returns false. */
export async function handlePayments(req, res, path, { json, readBody }) {
  if (path === RESET_PATH && req.method === 'POST') {
    provider = freshProvider()
    settings = freshSettings()
    statementCards = freshCards()
    statementLinks.clear()
    orders = freshOrders()
    json(res, 200, {})
    return true
  }
  if (path === SETTINGS_PATH) return handleSettings(req, res, { json, readBody })
  const order = path === ORDERS_PATH ? [path] : ORDER_ROUTE.exec(path)
  if (order) return handleOrders(req, res, order, { json, readBody })
  const staff = STAFF_STATEMENT_PATH.exec(path)
  if (staff) {
    if (!capabilitiesForRequest(req.headers.cookie, [PAYMENTS_LINKS_MANAGE]).includes(PAYMENTS_LINKS_MANAGE)) {
      json(res, 403, { code: 'forbidden', message: 'forbidden' })
      return true
    }
    const answer = staffStatement(req.method, Number(staff[1]), Boolean(staff[2]))
    json(res, answer.status, answer.body)
    return true
  }
  if (path === LINKS_PATH && req.method === 'POST') {
    if (!capabilitiesForRequest(req.headers.cookie, [PAYMENTS_LINKS_MANAGE]).includes(PAYMENTS_LINKS_MANAGE)) {
      json(res, 403, { code: 'forbidden', message: 'forbidden' })
      return true
    }
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    const result = createLink(body)
    json(res, result.status, result.body)
    return true
  }
  const route = path === LIST_PATH ? 'list' : path === `${LIST_PATH}/${provider.id}` ? 'record' : path === `${LIST_PATH}/${provider.id}/sync` ? 'sync' : null
  if (!route) return false
  if (!capabilitiesForRequest(req.headers.cookie, [PAYMENTS_MANAGE]).includes(PAYMENTS_MANAGE)) {
    json(res, 403, { code: 'forbidden', message: 'forbidden' })
    return true
  }
  if (route === 'list' && req.method === 'GET') {
    json(res, 200, { items: [dump(provider)], total: 1 })
    return true
  }
  if (route === 'record' && req.method === 'PATCH') {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    const result = update(body)
    json(res, result.status, result.body)
    return true
  }
  if (route === 'sync' && req.method === 'POST') {
    const result = sync()
    json(res, result.status, result.body)
    return true
  }
  return false
}
