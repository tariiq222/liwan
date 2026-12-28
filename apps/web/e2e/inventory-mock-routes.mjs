// Part of the isolated UI mock stack: the routes of liwan_inventory, shaped like packages/contracts/src/inventory. One
// in-memory stock that follows the server's rules, so the stock, ledger, transfer, count, scrap, location and settings
// pages can be exercised end to end:
//  - a picking moves draft -> confirmed -> assigned -> done (confirm, reserve, validate) or to cancelled; any other move
//    answers 422 `invalid_state`, and `actions` reports exactly the open moves;
//  - validating below the demand leaves a backorder for the rest; taking a product below zero while the setting is `block`
//    answers 422 `negative_stock` with `details.items`;
//  - a count replaces the balance of each product in the location; scrapping past the balance follows the same block rule;
//  - the settings carry a revision (a stale one answers 409 `conflict`); turning `block` on while a negative balance exists
//    answers 422 `negative_stock_exists`; the cookie `mock_caps=reader` (the shared one) drops every `.manage` capability, so the settings read `can_manage: false`;
//  - the valuation of liwan_inventory_finance (the cookie `mock_feature_off=finance.enabled` takes it away): `valuation` and `cost_method` ride on
//    the settings, switching either while stock is held or valued moves sit in an open period answers 422 `valuation_in_use` until a
//    closing is posted; `real_time` answers 422 `stock_accounts_missing` while the cookie `mock_stock_accounts=missing` is set; the
//    closing preview is the gap between the stock value and what the closings booked, the post repeats its digest (409 `closing_changed`
//    when stock moved) and a posted closing leaves no gap. Days up to 2026-10-31 are locked.
import { createHash } from 'node:crypto'
import { capabilitiesForRequest, featuresOffForRequest } from './mock-capabilities.mjs'
import { activeMockProducts, findMockProduct } from './products-mock-routes.mjs'

export const INVENTORY_CAPABILITIES = ['inventory.stock.read', 'inventory.stock.manage', 'inventory.settings.manage']
// The finance rights the valuation routes ask for on top of the inventory ones (the shared mock already grants them).
const VALUATION_CAPABILITIES = ['finance.closing.read', 'finance.closing.manage', 'finance.setup.manage']

const RESET_PATH = '/api/v1/__mock/reset-inventory'
const BASE = '/api/v1/inventory'
const WAREHOUSE = { id: 1, name: 'المستودع الرئيسي' }
const COMPANY = { id: 1, name: 'LiwanOS' }
const ref = (id, name) => ({ id, name })

const freshLocations = () => [
  { id: 1, name: 'المخزون', complete_name: 'الرئيسي/المخزون', usage: 'internal', parent: null, warehouse: WAREHOUSE, company: COMPANY, active: true },
  { id: 2, name: 'الرف أ', complete_name: 'الرئيسي/المخزون/الرف أ', usage: 'internal', parent: ref(1, 'المخزون'), warehouse: WAREHOUSE, company: COMPANY, active: true },
  { id: 3, name: 'الرف ب', complete_name: 'الرئيسي/المخزون/الرف ب', usage: 'internal', parent: ref(1, 'المخزون'), warehouse: WAREHOUSE, company: COMPANY, active: true },
  { id: 4, name: 'الموردون', complete_name: 'الشركاء/الموردون', usage: 'supplier', parent: null, warehouse: null, company: null, active: true },
  { id: 5, name: 'العملاء', complete_name: 'الشركاء/العملاء', usage: 'customer', parent: null, warehouse: null, company: null, active: true },
  { id: 6, name: 'رف قديم', complete_name: 'الرئيسي/المخزون/رف قديم', usage: 'internal', parent: ref(1, 'المخزون'), warehouse: WAREHOUSE, company: COMPANY, active: false },
]
// (product id, location id) -> {quantity, reserved}
const freshQuants = () => new Map([
  ['201|2', { quantity: 40, reserved: 0 }], ['202|2', { quantity: 6, reserved: 2 }], ['203|3', { quantity: -3, reserved: 0 }], ['201|3', { quantity: 12, reserved: 0 }],
])
let locations = freshLocations()
let quants = freshQuants()
let pickings = []
let moves = []
let adjustments = []
let scraps = []
let settings = { negative_stock: 'block', revision: 1, valuation: 'periodic', cost_method: 'standard' }
let closings = []
let nextId = 100
const next = () => nextId++

const PRESETS = [
  { key: 'services', values: { negative_stock: 'block', valuation: 'periodic', cost_method: 'standard' } },
  { key: 'trading', values: { negative_stock: 'block', valuation: 'real_time', cost_method: 'average' } },
  { key: 'contracting', values: { negative_stock: 'allow', valuation: 'periodic', cost_method: 'standard' } },
  { key: 'import_distribution', values: { negative_stock: 'block', valuation: 'real_time', cost_method: 'fifo' } },
]
const VALUATION_KEYS = ['valuation', 'cost_method']
const LOCKED_THROUGH = '2026-10-31'
const UNIT_COST = { 201: 12.5, 202: 40, 203: 75 }
const VALUATION_ACCOUNT = { id: 41, code: '131100', name: 'تقييم المخزون' }
const VARIATION_ACCOUNT = { id: 42, code: '131200', name: 'فروقات المخزون' }
const MISSING_ACCOUNTS = ['stock_journal', 'stock_variation_account']
const round2 = value => Math.round(value * 100) / 100
const dayOf = date => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
const refusal = (status, code, message, extra = {}) => ({ status, body: { code, message, ...extra } })
const productRef = id => { const product = findMockProduct(id); return product ? ref(product.id, product.name) : ref(id, `منتج ${id}`) }
const locationRef = id => { const location = locations.find(item => item.id === id); return location ? ref(location.id, location.name) : ref(id, `موقع ${id}`) }
const quant = (productId, locationId) => quants.get(`${productId}|${locationId}`) ?? { quantity: 0, reserved: 0 }
const setQuant = (productId, locationId, change) => quants.set(`${productId}|${locationId}`, { ...quant(productId, locationId), ...change })

// What stock is worth now, what the posted closings booked, and the entry that would close the difference.
const stockValue = () => round2([...quants.entries()].reduce((sum, [key, value]) => {
  const [productId, locationId] = key.split('|').map(Number)
  return locationId <= 3 && value.quantity > 0 ? sum + value.quantity * (UNIT_COST[productId] ?? 0) : sum
}, 0))
const bookedValue = () => round2(closings.reduce((sum, closing) => sum + closing.amount, 0))
const closingLines = () => {
  const gap = round2(stockValue() - bookedValue())
  if (Math.abs(gap) < 0.005) return []
  const amount = Math.abs(gap)
  return gap > 0
    ? [{ account: VALUATION_ACCOUNT, debit: amount, credit: 0 }, { account: VARIATION_ACCOUNT, debit: 0, credit: amount }]
    : [{ account: VARIATION_ACCOUNT, debit: amount, credit: 0 }, { account: VALUATION_ACCOUNT, debit: 0, credit: amount }]
}
const totalsOf = lines => ({ debit: round2(lines.reduce((sum, line) => sum + line.debit, 0)), credit: round2(lines.reduce((sum, line) => sum + line.credit, 0)) })
const digestOf = (date, lines) => createHash('sha256').update(JSON.stringify({ date, lines })).digest('hex')
const lastClosingDate = () => closings.reduce((latest, closing) => (!latest || closing.date > latest ? closing.date : latest), null)
const stockOnHand = () => [...quants.entries()].filter(([key, value]) => Number(key.split('|')[1]) <= 3 && value.quantity !== 0).length
const openPeriodMoves = () => moves.filter(move => move.state === 'done' && move.date.slice(0, 10) > LOCKED_THROUGH).length

function closingPreview(date, accountsReady) {
  const lines = closingLines()
  const blockers = []
  if (date <= LOCKED_THROUGH) blockers.push('period_locked')
  if (!accountsReady) blockers.push('stock_accounts_missing')
  if (lastClosingDate() && date < lastClosingDate()) blockers.push('date_before_last_closing')
  if (date > dayOf(new Date())) blockers.push('date_in_future')
  if (!lines.length) blockers.push('nothing_to_close')
  return { date, lines, totals: totalsOf(lines), digest: digestOf(date, lines), blockers }
}
// Switching is refused with stock held or valued moves in an open period unless the books are closed (no gap).
function valuationInUse() {
  const booksClosed = closingLines().length === 0
  if (!(stockOnHand() || openPeriodMoves()) || booksClosed) return null
  return refusal(422, 'valuation_in_use', 'valuation in use', { field: 'valuation', details: { stock_on_hand: stockOnHand(), open_period_moves: openPeriodMoves(), unclosed_companies: 1, next_step: 'stock_closing' } })
}

function seed() {
  const stamp = new Date('2026-12-14T09:00:00Z').toISOString()
  pickings = [
    { id: 1, name: 'WH/INT/00001', kind: 'internal', state: 'assigned', scheduled_date: stamp, source_location_id: 2, destination_location_id: 3, partner: null, source: null, note: null, backorder_of: null, lines: [{ id: 1, product_id: 201, demand: 10, reserved: 10, done: 0 }] },
    { id: 2, name: 'WH/IN/00001', kind: 'receipt', state: 'confirmed', scheduled_date: stamp, source_location_id: 4, destination_location_id: 2, partner: ref(9, 'شركة التوريد'), source: { kind: 'purchase', id: 7, name: 'PO0007' }, note: null, backorder_of: null, lines: [{ id: 2, product_id: 202, demand: 20, reserved: 0, done: 0 }] },
    { id: 3, name: 'WH/INT/00002', kind: 'internal', state: 'draft', scheduled_date: null, source_location_id: 3, destination_location_id: 2, partner: null, source: null, note: 'نقل تجريبي', backorder_of: null, lines: [{ id: 3, product_id: 201, demand: 4, reserved: 0, done: 0 }] },
  ]
  moves = [
    { id: 1, kind: 'receipt', state: 'done', date: '2026-12-10T08:00:00Z', reference: 'WH/IN/00000', picking_id: null, product_id: 201, source_id: 4, destination_id: 2, quantity: 40 },
    { id: 2, kind: 'internal', state: 'assigned', date: stamp, reference: 'WH/INT/00001', picking_id: 1, product_id: 201, source_id: 2, destination_id: 3, quantity: 10 },
  ]
}
seed()

const pickingRow = picking => ({
  id: picking.id, name: picking.name, kind: picking.kind, state: picking.state, scheduled_date: picking.scheduled_date,
  source_location: locationRef(picking.source_location_id), destination_location: locationRef(picking.destination_location_id),
  warehouse: WAREHOUSE, partner: picking.partner, source: picking.source,
})
const actionsOf = (picking, manage) => ({
  edit: manage && picking.state === 'draft', confirm: manage && picking.state === 'draft',
  reserve: manage && picking.state === 'confirmed', validate: manage && ['confirmed', 'assigned'].includes(picking.state),
  cancel: manage && ['draft', 'confirmed', 'assigned', 'waiting'].includes(picking.state),
})
const pickingDetail = (picking, manage) => ({
  ...pickingRow(picking), note: picking.note, backorder_of: picking.backorder_of,
  lines: picking.lines.map(line => ({ id: line.id, product: productRef(line.product_id), unit: 'قطعة', demand: line.demand, reserved: line.reserved, done: line.done })),
  actions: actionsOf(picking, manage),
})

function page(url, rows) {
  const q = (url.searchParams.get('q') ?? '').trim().toLowerCase()
  const offset = Math.max(0, Number(url.searchParams.get('offset') ?? 0) || 0)
  const limit = Math.max(1, Number(url.searchParams.get('limit') ?? 25) || 25)
  const matches = q ? rows.filter(row => JSON.stringify(row).toLowerCase().includes(q)) : rows
  return { items: matches.slice(offset, offset + limit), total: matches.length }
}
function stockRows() {
  return [...quants.entries()].map(([key, value]) => {
    const [productId, locationId] = key.split('|').map(Number)
    return { product: productRef(productId), location: locationRef(locationId), warehouse: WAREHOUSE, unit: 'قطعة', quantity: value.quantity, reserved: value.reserved, available: value.quantity - value.reserved, negative: value.quantity < 0 }
  })
}
const negativeItems = () => stockRows().filter(row => row.negative).map(row => ({ product: row.product, location: row.location, quantity: row.quantity }))
const wouldGoNegative = (productId, locationId, take) => settings.negative_stock === 'block' && quant(productId, locationId).quantity - take < 0

function negativeRefusal(items) {
  return refusal(422, 'negative_stock', 'negative stock', { details: { items: items.map(item => ({ product: productRef(item.productId), location: locationRef(item.locationId), quantity_after: quant(item.productId, item.locationId).quantity - item.take })) } })
}
function addMove(kind, state, picking, productId, sourceId, destinationId, quantity, reference) {
  moves.unshift({ id: next(), kind, state, date: new Date().toISOString(), reference, picking_id: picking?.id ?? null, product_id: productId, source_id: sourceId, destination_id: destinationId, quantity })
}

function validatePicking(picking, body) {
  const done = new Map((body.lines ?? []).map(line => [line.line_id, line.quantity]))
  const taken = picking.lines.map(line => ({ line, quantity: done.has(line.id) ? done.get(line.id) : line.reserved || line.demand }))
  const refused = taken.filter(({ line, quantity }) => picking.source_location_id <= 3 && wouldGoNegative(line.product_id, picking.source_location_id, quantity))
  if (refused.length) return negativeRefusal(refused.map(({ line, quantity }) => ({ productId: line.product_id, locationId: picking.source_location_id, take: quantity })))
  const rest = []
  for (const { line, quantity } of taken) {
    line.done = quantity
    if (picking.source_location_id <= 3) setQuant(line.product_id, picking.source_location_id, { quantity: quant(line.product_id, picking.source_location_id).quantity - quantity })
    setQuant(line.product_id, picking.destination_location_id, { quantity: quant(line.product_id, picking.destination_location_id).quantity + quantity })
    addMove(picking.kind, 'done', picking, line.product_id, picking.source_location_id, picking.destination_location_id, quantity, picking.name)
    if (quantity < line.demand) rest.push({ id: next(), product_id: line.product_id, demand: line.demand - quantity, reserved: 0, done: 0 })
  }
  picking.state = 'done'
  if (rest.length) pickings.unshift({ ...picking, id: next(), name: `${picking.name}-BO`, state: 'confirmed', backorder_of: ref(picking.id, picking.name), lines: rest })
  return null
}

export async function handleInventory(req, res, path, url, { json, readBody }) {
  if (path === RESET_PATH && req.method === 'POST') {
    locations = freshLocations(); quants = freshQuants(); adjustments = []; scraps = []; closings = []
    settings = { negative_stock: 'block', revision: 1, valuation: 'periodic', cost_method: 'standard' }; nextId = 100; seed()
    json(res, 200, {})
    return true
  }
  if (!path.startsWith(`${BASE}/`) && path !== BASE) return false
  const caps = capabilitiesForRequest(req.headers.cookie, [...INVENTORY_CAPABILITIES, ...VALUATION_CAPABILITIES])
  const manage = caps.includes('inventory.stock.manage')
  const withFinance = !featuresOffForRequest(req.headers.cookie).includes('finance.enabled')
  const accountsReady = !/(?:^|;\s*)mock_stock_accounts=missing(?:;|$)/.test(req.headers.cookie ?? '')
  const canManageValuation = caps.includes('inventory.settings.manage') && caps.includes('finance.setup.manage')
  // The valuation keys of liwan_inventory_finance ride on the settings only while the tenant has Finance.
  const settingsBody = () => ({
    negative_stock: settings.negative_stock, revision: settings.revision, can_manage: caps.includes('inventory.settings.manage'),
    ...(withFinance ? { valuation: settings.valuation, cost_method: settings.cost_method, can_manage_valuation: canManageValuation } : {}),
  })
  const send = result => json(res, result.status, result.body)
  const need = capability => { if (caps.includes(capability)) return true; json(res, 403, { code: 'forbidden', message: 'forbidden' }); return false }
  let body = {}
  if (req.method === 'POST' || req.method === 'PATCH') {
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
  }
  const sub = path.slice(BASE.length)
  if (!need('inventory.stock.read')) return true
  const record = sub.match(/^\/(pickings|locations)\/(\d+)(?:\/(\w+))?$/)

  if (sub === '/products/pick' && req.method === 'GET') {
    if (!need('inventory.stock.manage')) return true
    json(res, 200, page(url, activeMockProducts().filter(product => product.type === 'goods').map(product => ref(product.id, product.name))))
  } else if (sub === '/stock' && req.method === 'GET') {
    const locationId = Number(url.searchParams.get('location_id') ?? 0)
    const negative = url.searchParams.get('negative') === 'true'
    const rows = stockRows().filter(row => (!locationId || row.location.id === locationId) && (!negative || row.negative))
    json(res, 200, page(url, rows))
  } else if (sub === '/moves' && req.method === 'GET') {
    const kind = url.searchParams.get('kind'); const state = url.searchParams.get('state')
    const rows = moves.filter(move => (!kind || move.kind === kind) && (!state || move.state === state)).map(move => ({
      id: move.id, kind: move.kind, state: move.state, date: move.date, reference: move.reference, picking: move.picking_id ? ref(move.picking_id, move.reference) : null,
      product: productRef(move.product_id), source: locationRef(move.source_id), destination: locationRef(move.destination_id), quantity: move.quantity, unit: 'قطعة',
    }))
    json(res, 200, page(url, rows))
  } else if (sub === '/pickings' && req.method === 'GET') {
    const kind = url.searchParams.get('kind'); const state = url.searchParams.get('state')
    json(res, 200, page(url, pickings.filter(p => (!kind || p.kind === kind) && (!state || p.state === state)).map(pickingRow)))
  } else if (sub === '/pickings' && req.method === 'POST') {
    if (!need('inventory.stock.manage')) return true
    const picking = { id: next(), name: `WH/INT/${String(next()).padStart(5, '0')}`, kind: 'internal', state: 'draft', scheduled_date: body.scheduled_date ?? null, source_location_id: body.source_location_id, destination_location_id: body.destination_location_id, partner: null, source: null, note: body.note ?? null, backorder_of: null, lines: (body.lines ?? []).map(line => ({ id: next(), product_id: line.product_id, demand: line.quantity, reserved: 0, done: 0 })) }
    if (picking.source_location_id === picking.destination_location_id) return send(refusal(422, 'invalid', 'same location', { field: 'destination_location_id' })), true
    pickings.unshift(picking)
    json(res, 201, pickingDetail(picking, manage))
  } else if (record?.[1] === 'pickings') {
    const picking = pickings.find(item => item.id === Number(record[2]))
    if (!picking) return json(res, 404, { code: 'not_found', message: 'not found' }), true
    const action = record[3]
    if (req.method === 'GET' && !action) return json(res, 200, pickingDetail(picking, manage)), true
    if (req.method !== 'POST' || !need('inventory.stock.manage')) return true
    if (!actionsOf(picking, true)[action]) return send(refusal(422, 'invalid_state', 'not allowed in this state')), true
    if (action === 'confirm') picking.state = 'confirmed'
    else if (action === 'cancel') picking.state = 'cancelled'
    else if (action === 'reserve') { picking.state = 'assigned'; picking.lines.forEach((line) => { line.reserved = line.demand }) }
    else if (action === 'validate') { const failure = validatePicking(picking, body); if (failure) return send(failure), true }
    json(res, 200, pickingDetail(picking, manage))
  } else if (sub === '/adjustments' && req.method === 'GET') {
    const at = Number(url.searchParams.get('location_id') ?? 0)
    json(res, 200, page(url, adjustments.filter(row => !at || row.location.id === at)))
  } else if (sub === '/adjustments' && req.method === 'POST') {
    if (!need('inventory.stock.manage')) return true
    const applied = body.lines.map((line) => {
      const previous = quant(line.product_id, body.location_id).quantity
      setQuant(line.product_id, body.location_id, { quantity: line.count })
      addMove('adjustment', 'done', null, line.product_id, body.location_id, body.location_id, line.count - previous, 'جرد')
      return { id: next(), date: new Date().toISOString(), reference: 'INV/جرد', product: productRef(line.product_id), location: locationRef(body.location_id), unit: 'قطعة', previous, counted: line.count, difference: line.count - previous }
    })
    adjustments.unshift(...applied)
    json(res, 201, { items: applied, total: applied.length })
  } else if (sub === '/scraps' && req.method === 'GET') {
    const at = Number(url.searchParams.get('location_id') ?? 0)
    json(res, 200, page(url, scraps.filter(row => !at || row.location.id === at)))
  } else if (sub === '/scraps' && req.method === 'POST') {
    if (!need('inventory.stock.manage')) return true
    if (wouldGoNegative(body.product_id, body.location_id, body.quantity)) return send(negativeRefusal([{ productId: body.product_id, locationId: body.location_id, take: body.quantity }])), true
    setQuant(body.product_id, body.location_id, { quantity: quant(body.product_id, body.location_id).quantity - body.quantity })
    const scrap = { id: next(), name: `SP/${String(nextId).padStart(5, '0')}`, date: new Date().toISOString(), product: productRef(body.product_id), location: locationRef(body.location_id), quantity: body.quantity, unit: 'قطعة', reason: body.reason ?? null }
    scraps.unshift(scrap)
    addMove('scrap', 'done', null, body.product_id, body.location_id, 6, body.quantity, scrap.name)
    json(res, 201, scrap)
  } else if (sub === '/warehouses' && req.method === 'GET') {
    json(res, 200, { items: [{ id: 1, name: WAREHOUSE.name, code: 'WH', company: COMPANY, stock_location: ref(1, 'المخزون') }], total: 1 })
  } else if (sub === '/locations' && req.method === 'GET') {
    const usage = url.searchParams.get('usage'); const archived = url.searchParams.get('archived') === 'true'
    json(res, 200, page(url, locations.filter(item => item.active !== archived && (!usage || item.usage === usage))))
  } else if (sub === '/locations' && req.method === 'POST') {
    if (!need('inventory.stock.manage')) return true
    const parent = locations.find(item => item.id === body.parent_id)
    if (!parent) return send(refusal(422, 'invalid', 'parent', { field: 'parent_id' })), true
    const location = { id: next(), name: body.name, complete_name: `${parent.complete_name}/${body.name}`, usage: 'internal', parent: ref(parent.id, parent.name), warehouse: WAREHOUSE, company: COMPANY, active: true }
    locations.push(location)
    json(res, 201, location)
  } else if (record?.[1] === 'locations') {
    const location = locations.find(item => item.id === Number(record[2]))
    if (!location) return json(res, 404, { code: 'not_found', message: 'not found' }), true
    const action = record[3]
    if (req.method === 'GET') return json(res, 200, location), true
    if (!need('inventory.stock.manage')) return true
    if (action === 'archive' || action === 'restore') {
      const holds = [...quants.entries()].some(([key, value]) => key.endsWith(`|${location.id}`) && value.quantity !== 0)
      if (action === 'archive' && holds) return send(refusal(422, 'location_in_use', 'holds stock')), true
      location.active = action === 'restore'
    } else if (req.method === 'PATCH') {
      if (body.name) { location.name = body.name; location.complete_name = `${location.parent?.name ?? ''}/${body.name}` }
    }
    json(res, 200, location)
  } else if (sub === '/settings' && req.method === 'GET') {
    json(res, 200, settingsBody())
  } else if (sub === '/settings' && req.method === 'PATCH') {
    if (!need('inventory.settings.manage')) return true
    if (body.revision !== settings.revision) return send(refusal(409, 'conflict', 'stale revision')), true
    if (body.negative_stock === 'block' && settings.negative_stock === 'allow' && negativeItems().length) return send(refusal(422, 'negative_stock_exists', 'negative stock exists', { details: { items: negativeItems(), hidden: 0 } })), true
    const asked = VALUATION_KEYS.filter(key => body[key] !== undefined)
    if (asked.length && (!withFinance || !canManageValuation)) return json(res, 403, { code: withFinance ? 'forbidden' : 'feature_not_included', message: 'forbidden' }), true
    const invalid = asked.find(key => !(key === 'valuation' ? ['periodic', 'real_time'] : ['standard', 'average', 'fifo']).includes(body[key]))
    if (invalid) return send(refusal(422, 'invalid', 'invalid choice', { field: invalid })), true
    if (asked.some(key => body[key] !== settings[key])) {
      const inUse = valuationInUse()
      if (inUse) return send(inUse), true
      if (body.valuation === 'real_time' && settings.valuation !== 'real_time' && !accountsReady) return send(refusal(422, 'stock_accounts_missing', 'stock accounts missing', { field: 'valuation', details: { missing: MISSING_ACCOUNTS } })), true
    }
    settings = {
      negative_stock: body.negative_stock ?? settings.negative_stock, valuation: body.valuation ?? settings.valuation,
      cost_method: body.cost_method ?? settings.cost_method, revision: settings.revision + 1,
    }
    json(res, 200, settingsBody())
  } else if (sub === '/settings/presets' && req.method === 'GET') {
    if (need('inventory.settings.manage')) {
      const keys = withFinance ? ['negative_stock', ...VALUATION_KEYS] : ['negative_stock']
      const items = PRESETS.map(preset => {
        const values = Object.fromEntries(keys.map(key => [key, preset.values[key]]))
        return { key: preset.key, values, matches: keys.every(key => values[key] === settings[key]) }
      })
      json(res, 200, { items, total: items.length })
    }
  } else if (sub === '/valuation' && req.method === 'GET') {
    if (!withFinance) return json(res, 403, { code: 'feature_not_included', message: 'finance is not included' }), true
    if (!need('finance.closing.read')) return true
    const today = dayOf(new Date())
    const preview = closingPreview(today, accountsReady)
    const due = preview.lines.length > 0
    json(res, 200, {
      valuation: settings.valuation, cost_method: settings.cost_method,
      readiness: { ready: accountsReady, missing: accountsReady ? [] : MISSING_ACCOUNTS }, deliveries_enabled: false,
      in_use: { stock_on_hand: stockOnHand(), open_period_moves: openPeriodMoves() },
      closing: { last_date: lastClosingDate(), due, lines: preview.lines.length, total_debit: preview.totals.debit },
      can_close: manage && caps.includes('finance.closing.manage'),
    })
  } else if (sub === '/valuation/closing-preview' && req.method === 'GET') {
    if (!withFinance) return json(res, 403, { code: 'feature_not_included', message: 'finance is not included' }), true
    if (!need('finance.closing.read')) return true
    json(res, 200, closingPreview(url.searchParams.get('date') ?? dayOf(new Date()), accountsReady))
  } else if (sub === '/valuation/closing' && req.method === 'POST') {
    if (!withFinance) return json(res, 403, { code: 'feature_not_included', message: 'finance is not included' }), true
    if (!need('inventory.stock.manage') || !need('finance.closing.manage')) return true
    const date = body.date ?? dayOf(new Date())
    const preview = closingPreview(date, accountsReady)
    if (preview.blockers.includes('nothing_to_close')) return send(refusal(422, 'nothing_to_close', 'nothing to close')), true
    if (body.digest !== preview.digest) return send(refusal(409, 'closing_changed', 'the preview changed')), true
    const blocker = preview.blockers[0]
    if (blocker === 'period_locked') return send(refusal(422, 'period_locked', 'period locked', { field: 'date' })), true
    if (blocker === 'stock_accounts_missing') return send(refusal(422, 'stock_accounts_missing', 'stock accounts missing', { details: { missing: MISSING_ACCOUNTS } })), true
    if (blocker) return send(refusal(422, 'invalid', blocker, { field: 'date' })), true
    const id = next()
    closings.push({ id, date, amount: round2(stockValue() - bookedValue()) })
    json(res, 200, { entry: { id, name: `STJ/2026/${String(closings.length).padStart(5, '0')}`, date }, lines: preview.lines, totals: preview.totals })
  } else {
    return false
  }
  return true
}
