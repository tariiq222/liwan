// Synthetic CRM for the isolated mock (MODULE_UI_PREVIEW=1): the settings, the terms and the five settings lists.
// Shapes follow packages/contracts/src/crm. It keeps state, so the settings page can save against it; POST
// /api/v1/__mock/reset-crm restores the seeds between spec runs. Revision conflicts answer 409 like the server.
import { moduleUiCapabilities } from './module-ui-preview-data.mjs'
import { findMockProduct } from './products-mock-routes.mjs'
import { salesCrmCanQuote, salesCrmWinByOrder, setSalesCrmPlan, setSalesCrmWin } from './sales-crm-mock-state.mjs'

const SEED_PROPERTIES = [
  { key: 'sector', label: 'القطاع', type: 'selection', options: [{ key: 'retail', label: 'تجزئة' }, { key: 'services', label: 'خدمات' }] },
  { key: 'city', label: 'المدينة', type: 'char' },
  { key: 'branch_count', label: 'عدد الفروع', type: 'integer' },
  { key: 'decision_maker', label: 'صاحب القرار', type: 'boolean' },
  { key: 'follow_up_on', label: 'موعد المتابعة', type: 'date' },
  { key: 'interests', label: 'الاهتمامات', type: 'tags', options: [{ key: 'pricing', label: 'الأسعار' }, { key: 'support', label: 'الدعم' }] },
]
const seedSettings = () => ({
  revision: 0,
  values: {
    preset: 'phone_packages',
    followup_attempts: 2,
    followup_interval_hours: 24,
    after_attempts: 'lost',
    recycle_enabled: true,
    recycle_after_days: 30,
    recycle_cycles: 1,
    distribution_mode: 'round_robin',
    start_stage_mode: 'auto',
    start_stage_id: null,
    distribution_user_ids: [2],
    visibility: 'own',
    view_log_enabled: false,
    view_log_retention_months: 12,
    discount_allowed: true,
    discount_max_percent: 10,
    price_above_list: 'managers',
    terms: {
      customer: { ar: { singular: 'عميل', plural: 'عملاء' }, en: { singular: 'customer', plural: 'customers' }, gender: 'm' },
      opportunity: { ar: { singular: 'فرصة', plural: 'فرص' }, en: { singular: 'opportunity', plural: 'opportunities' }, gender: 'f' },
      package: { ar: { singular: 'باقة', plural: 'باقات' }, en: { singular: 'plan', plural: 'plans' }, gender: 'f' },
    },
    lead_properties: SEED_PROPERTIES,
  },
})
const OPTIONS = {
  preset: ['general', 'phone_packages', 'professional_services', 'projects_contracts', 'education'],
  after_attempts: ['lost', 'manager'],
  distribution_mode: ['round_robin', 'manual', 'on_import'],
  start_stage_mode: ['auto', 'stage'],
  visibility: ['own', 'all'],
  price_above_list: ['forbid', 'managers', 'everyone'],
  term_gender: ['m', 'f'],
  followup_attempts: { min: 0, max: 10 },
  followup_interval_hours: { min: 1, max: 720 },
  recycle_after_days: { min: 1, max: 365 },
  recycle_cycles: { min: 0, max: 5 },
    view_log_retention_months: { min: 1, max: 60 },
  discount_max_percent: { min: 0, max: 100 },
  property_types: ['char', 'text', 'integer', 'float', 'boolean', 'date', 'datetime', 'selection', 'tags'],
  property_limits: { max_properties: 50, max_options: 100, max_label: 64 },
}
const PRESETS = {
  general: { followup_attempts: 0, distribution_mode: 'manual' },
  phone_packages: { followup_attempts: 2, followup_interval_hours: 24, after_attempts: 'lost', distribution_mode: 'round_robin', visibility: 'own', discount_allowed: true, discount_max_percent: 10 },
  professional_services: { followup_attempts: 3, followup_interval_hours: 48, after_attempts: 'manager', distribution_mode: 'manual', visibility: 'own', discount_allowed: true, discount_max_percent: 10, price_above_list: 'managers' },
  projects_contracts: { followup_attempts: 2, followup_interval_hours: 72, after_attempts: 'manager', distribution_mode: 'manual', visibility: 'all', discount_allowed: true, discount_max_percent: 5, price_above_list: 'forbid' },
  education: { followup_attempts: 4, followup_interval_hours: 24, after_attempts: 'lost', distribution_mode: 'round_robin', visibility: 'own', discount_allowed: true, discount_max_percent: 15, price_above_list: 'forbid' },
}
const seedLists = () => ({
  stages: [
    { id: 1, name: 'جديد', sequence: 10, is_won: false, active: true },
    { id: 2, name: 'تم التواصل', sequence: 20, is_won: false, active: true },
    { id: 3, name: 'مهتم', sequence: 30, is_won: false, active: true },
    { id: 4, name: 'تم البيع', sequence: 40, is_won: true, active: true },
  ],
  outcomes: [
    { id: 1, name: 'لا يرد', effect: 'follow_up', lost_reason_id: null, active: true },
    { id: 2, name: 'سيفكر', effect: 'follow_up', lost_reason_id: null, active: true },
    { id: 3, name: 'تم البيع', effect: 'won', lost_reason_id: null, active: true },
    { id: 4, name: 'غير مهتم', effect: 'lost', lost_reason_id: 1, active: true },
    { id: 5, name: 'رقم خاطئ', effect: 'lost', lost_reason_id: null, active: true },
  ],
  'lost-reasons': [
    { id: 1, name: 'غير مهتم', active: true, protected: false },
    { id: 2, name: 'استنفاد محاولات الاتصال', active: true, protected: true },
  ],
  sources: [
    { id: 1, name: 'الموقع', active: true },
    { id: 2, name: 'معرض', active: true },
    { id: 3, name: 'واتساب', active: true },
    { id: 4, name: 'تيك توك', active: true },
    { id: 5, name: 'ملف إكسل', active: true },
    { id: 6, name: 'بريد إلكتروني', active: true },
    { id: 7, name: 'اتصال هاتفي', active: true },
    { id: 8, name: 'زيارة للفرع', active: true },
    { id: 9, name: 'توصية من عميل', active: true },
    { id: 10, name: 'إنستغرام', active: true },
    { id: 11, name: 'سناب شات', active: true },
  ],
  // The company's packages are products of the products service (products-mock-routes.mjs): the unit price as typed on the product.
  packages: [
    { id: 1, name: 'باقة أساسية', price: 120, description: 'مكالمات محدودة', active: true },
    { id: 2, name: 'باقة متقدمة', price: 280, description: 'مكالمات غير محدودة', active: true },
  ],
})

const USER_NAMES = { 2: 'Admin', 3: 'ليلى الحربي', 4: 'خالد الشمري' }
// Opportunities and their calls. Times are relative to the moment the mock starts (or resets), in the contract's UTC format.
const HOUR = 3_600_000
const iso = offsetHours => new Date(Math.round((Date.now() + offsetHours * HOUR) / 1000) * 1000).toISOString().replace('.000Z', 'Z')
// Seeded records fall on the last ten days, kept inside the current month so the month figures hold on its first days.
const seededCreatedAt = (id) => {
  const monthStart = new Date(new Date().getFullYear(), new Date().getMonth(), 1).getTime()
  const at = Math.max(Date.now() - 24 * (10 - id) * HOUR, monthStart)
  return new Date(Math.round(at / 1000) * 1000).toISOString().replace('.000Z', 'Z')
}
const ref = (rows, id) => { const row = rows.find(item => item.id === id); return row ? { id: row.id, name: row.name } : null }
const mockUserRef = id => (id ? { id, name: USER_NAMES[id] ?? `#${id}` } : null)
// A record's custom fields: the company definition in order, each field carrying the value given for its
// key, or the empty value of its type (an empty tags list, an unchecked boolean, nothing for the rest).
const emptyValue = field => (field.type === 'tags' ? [] : field.type === 'boolean' ? false : null)
const propertiesOf = (definition, values = {}) => definition.map(field => ({
  ...field, value: field.key in values ? values[field.key] : emptyValue(field),
}))
const valuesOf = properties => Object.fromEntries(properties.map(field => [field.key, field.value]))
// A definition patch sends the whole ordered list: the server gives a new field, and a new option, its key.
let nextPropertyKey = 1
const serverKey = () => `p${nextPropertyKey++}`
const withKeys = ({ key, options, ...field }) => ({
  key: key ?? serverKey(), ...field, ...(options && { options: options.map(({ key, label }) => ({ key: key ?? serverKey(), label })) }),
})
// The two flags of the shape follow the Sales bridge at every read: a record keeps no copy of them.
const withWinFlags = row => Object.defineProperties(row, {
  win_by_order: { get: () => salesCrmWinByOrder(), enumerable: true },
  can_quote: { get: () => salesCrmWinByOrder() && salesCrmCanQuote(), enumerable: true },
})
const seedOpportunities = () => {
  const base = { email: '', company_name: '', tags: [], notes: '', lost_reason: null, customer: null, package: null, list_price: 0, discount_percent: 0, final_price: 0, expected_revenue: 0, probability: 0, attempt_count: 0, next_call_at: null, cycle: 0, recycle_at: null, needs_manager: false, active: true, status: 'pending', references: [] }
  const row = (id, contact_name, phone, stageId, userId, sourceId, extra = {}) => withWinFlags({
    ...base, id, contact_name, phone, stage: ref(seedLists().stages, stageId), user: mockUserRef(userId), source: ref(seedLists().sources, sourceId),
    properties: propertiesOf(SEED_PROPERTIES), created_at: seededCreatedAt(id), ...extra,
  })
  return [
    row(1, 'أحمد العتيبي', '0501234567', 1, 2, 1, { attempt_count: 1, next_call_at: iso(-3), email: 'ahmad@example.com', company_name: 'شركة آفاق', tags: [{ id: 1, name: 'طلب عرض سعر' }, { id: 2, name: 'Website' }], probability: 25, notes: 'اتصل بعد الظهر\nيسأل عن التوصيل' }),
    row(2, 'سارة القحطاني', '0507654321', 2, 2, 2, {
      attempt_count: 1, next_call_at: iso(20), probability: 50,
      properties: propertiesOf(SEED_PROPERTIES, { sector: 'retail', city: 'الرياض', branch_count: 3, decision_maker: true, follow_up_on: '2026-12-01', interests: ['pricing'] }),
    }),
    row(3, 'محمد الدوسري', '0551112233', 3, 3, 1, { next_call_at: iso(48), probability: 75 }),
    row(4, 'نورة الزهراني', '0559988776', 1, null, 2),
    row(5, 'فهد الحربي', '0533344556', 4, 2, 1, { status: 'won', package: { id: 1, name: 'باقة أساسية' }, list_price: 120, discount_percent: 10, final_price: 108, expected_revenue: 108 }),
    row(6, 'ريم السبيعي', '0544455667', 1, 3, 1, { status: 'lost', active: false, lost_reason: { id: 1, name: 'غير مهتم' }, attempt_count: 1 }),
    row(7, 'عبدالله المطيري', '0566677889', 2, 4, 2, { attempt_count: 3, needs_manager: true }),
    row(8, 'هند الشهري', '0522200111', 3, 4, 1, { next_call_at: iso(-30) }),
  ]
}
const seedCalls = () => ({
  1: [{ id: 1, outcome: { id: 1, name: 'لا يرد' }, note: 'رنّ الهاتف ولم يُجب', duration_minutes: 0, user: mockUserRef(2), created_at: iso(-27) }],
  2: [{ id: 2, outcome: { id: 2, name: 'سيفكر' }, note: 'طلب مهلة حتى نهاية الأسبوع', duration_minutes: 4, user: mockUserRef(2), created_at: iso(-4) }],
  // A long history, newest first, to exercise the call log's paging.
  8: Array.from({ length: 45 }, (_, index) => ({ id: 100 + index, outcome: { id: 1, name: 'لا يرد' }, note: `محاولة رقم ${45 - index}`, duration_minutes: 0, user: mockUserRef(4), created_at: iso(-1 - index) })),
})

let settings = seedSettings()
let lists = seedLists()
let opportunities = seedOpportunities()
let calls = seedCalls()
let batches = []
let mappings = []
// When a won record was closed (the contract's opportunity has no such field); the seeded sale closed today, so the month figures hold on the first of a month.
const seedClosedAt = () => new Map([[5, iso(0)]])
let closedAt = seedClosedAt()
let linkedConversations = new Map()
const resetListeners = new Set()

export function onCrmPreviewReset(cb) {
  resetListeners.add(cb)
}

export function clearCrmLinkedConversations() {
  linkedConversations = new Map()
}

export function setOpportunityConversation(opportunityId, conversation) {
  const list = linkedConversations.get(opportunityId) ?? []
  const index = list.findIndex(item => item.id === conversation.id)
  if (index >= 0) list[index] = conversation
  else list.unshift(conversation)
  linkedConversations.set(opportunityId, list)
}

export function removeOpportunityConversation(opportunityId, conversationId) {
  const list = linkedConversations.get(opportunityId)
  if (!list) return
  const next = list.filter(item => item.id !== conversationId)
  if (next.length) linkedConversations.set(opportunityId, next)
  else linkedConversations.delete(opportunityId)
}
// Whether Sales is in the plan beside CRM (the bridge): off, an opportunity is won with a package. The switch
// `POST /api/v1/__mock/crm-win-by-order {on, can_quote}` puts Sales in the plan and links the second record to the customer
// «مؤسسة النخيل» (id 2), so a quotation can be written for it; `reset-crm` turns it off again. Whether an order then wins
// follows the Sales setting `opportunity_win` (sales-crm-mock-state.mjs), and a package win is refused with 409
// `crm_win_by_order` while it does.

/** The opportunity `id` as the mock keeps it, or undefined: the Sales bridge mock reads its customer and status. */
export const crmPreviewLead = id => opportunities.find(item => item.id === id)

/** Win the opportunity for `amount`, as an order does: no package, the won stage and no follow-up. A closed one stays as it is. */
export function crmPreviewWin(id, amount) {
  const lead = crmPreviewLead(id)
  if (!lead || !lead.active || lead.status === 'lost') return false
  if (lead.status === 'pending') closedAt.set(lead.id, iso(0))
  Object.assign(lead, { status: 'won', stage: ref(lists.stages, wonStage().id), package: null, list_price: 0, discount_percent: 0, final_price: amount, expected_revenue: amount, next_call_at: null, needs_manager: false })
  return true
}


const dumpSettings = () => ({
  values: settings.values,
  distribution_users: settings.values.distribution_user_ids.map(id => ({ id, name: USER_NAMES[id] ?? `#${id}` })),
  options: OPTIONS,
  revision: settings.revision,
  can_manage_tenant_lists: true,
})
const listPage = rows => ({ items: rows, total: rows.length })
const stale = { status: 409, body: { code: 'conflict', message: 'CRM settings changed; reload before saving' } }
const merge = (base, patch) => Object.fromEntries(Object.entries(base).map(([key, value]) => [
  key,
  patch[key] === undefined ? value : (value && typeof value === 'object' && !Array.isArray(value) ? merge(value, patch[key]) : patch[key]),
]))
const page = (rows, url) => {
  const offset = Number(url.searchParams.get('offset') ?? 0)
  const limit = Number(url.searchParams.get('limit') ?? 20)
  return { items: rows.slice(offset, offset + limit), total: rows.length }
}
function filterOpportunities(url, defaultStatus = 'open') {
  const param = name => url.searchParams.get(name)
  const q = (param('q') ?? '').trim().toLowerCase()
  const now = Date.now()
  const status = param('status') ?? defaultStatus
  return opportunities.filter(item => (status === 'all' || (status === 'open' ? item.status === 'pending' : item.status === status))
    && (status === 'lost' || status === 'all' || item.active)
    && (!param('stage_id') || item.stage?.id === Number(param('stage_id')))
    && (!param('user_id') || item.user?.id === Number(param('user_id')))
    && (!param('source_id') || item.source?.id === Number(param('source_id')))
    && (param('due') === null || (param('due') === 'true') === (item.next_call_at !== null && Date.parse(item.next_call_at) <= now))
    && (param('unassigned') === null || (param('unassigned') === 'true') === (item.user === null))
    && (param('needs_manager') === null || (param('needs_manager') === 'true') === item.needs_manager)
    && (!q || `${item.contact_name} ${item.phone} ${item.email}`.toLowerCase().includes(q)))
}

// The export keeps the list filters like the server does, but defaults to every status; the file is the {filename, body} the mock host sends as a download.
const csvCell = value => `"${String(value ?? '').replaceAll('"', '""')}"`
function exportFile(url) {
  const rows = filterOpportunities(url, 'all').map(item => [item.id, item.contact_name, item.phone, item.email, item.stage?.name, item.user?.name, item.source?.name, item.status].map(csvCell).join(','))
  return { file: { filename: 'crm-opportunities-2026-11-11.csv', body: `\uFEFFid,name,phone,email,stage,owner,source,status\n${rows.join('\n')}\n` } }
}
// The view log lists the opportunities the mock admin opened, newest first.
const viewLogs = () => [...opportunities].slice(0, 3).map((item, index) => ({ id: index + 1, user: mockUserRef(2), opportunity_id: item.id, viewed_at: iso(-(index + 1)) }))

// The create right of the mock persona, as the server decides it: an assigner always, a worker unless distribution is manual.
function canCreateOpportunity() {
  const holds = capability => moduleUiCapabilities.includes(capability)
  return holds('crm.leads.assign') || (settings.values.distribution_mode !== 'manual' && holds('crm.leads.work'))
}

export function crmPreviewData(path, url) {
  if (path === '/api/v1/crm/access') return { can_create: canCreateOpportunity() }
  if (path === '/api/v1/crm/settings') return dumpSettings()
  if (path === '/api/v1/crm/terms') return settings.values.terms
  const list = path.match(/^\/api\/v1\/crm\/(stages|outcomes|lost-reasons|sources|packages)$/)
  // `?active=all` is the settings page (archived rows too); without it only active rows are offered.
  if (list) return listPage(lists[list[1]].filter(row => url.searchParams.get('active') === 'all' || row.active))
  if (path === '/api/v1/crm/opportunities') return page(filterOpportunities(url), url)
  if (path === '/api/v1/crm/imports') return page(batches, url)
  if (path === '/api/v1/crm/import-mappings') return page(mappings, url)
  if (path === '/api/v1/crm/dashboard') return dashboard()
  if (path === '/api/v1/crm/export') return exportFile(url)
  if (path === '/api/v1/crm/audit/views') return page(viewLogs(), url)
  const record = path.match(/^\/api\/v1\/crm\/opportunities\/(\d+)(\/calls|\/conversations)?$/)
  if (record) {
    const found = opportunities.find(item => item.id === Number(record[1]))
    if (!found) return undefined
    if (record[2] === '/conversations') return page(linkedConversations.get(found.id) ?? [], url)
    return record[2] ? page(calls[found.id] ?? [], url) : found
  }
  return undefined
}

// A package is a product the company adds by its id (POST) and drops from its list (DELETE); there is no PATCH, and a
// product that cannot be picked answers 404 like the products service.
function packageWrite(method, id, rows, body) {
  if (method === 'POST' && !id) {
    const product = findMockProduct(body.product_id)
    if (!Number.isInteger(body.product_id) || Object.keys(body).length !== 1) return invalid('product_id', 'must be a product id')
    if (!product) return { status: 404, body: { code: 'not_found', message: 'Record does not exist' } }
    let created = rows.find(item => item.id === product.id)
    if (!created) {
      created = { id: product.id, name: product.name, price: product.unit_price, description: '', active: true }
      rows.push(created)
    }
    return { status: 200, body: created }
  }
  const target = rows.find(item => item.id === id)
  if (method === 'DELETE' && target) {
    rows.splice(rows.indexOf(target), 1)
    return { status: 200, body: target }
  }
  return method === 'DELETE' ? { status: 404, body: { code: 'not_found', message: 'Record does not exist' } } : undefined
}

// Archiving a stage: its opportunities must go to another active open stage (`move_to`) or the stage is refused.
function stageArchive(stage, moveTo) {
  const held = opportunities.filter(item => item.stage?.id === stage.id)
  if (stage.is_won) return invalid('id', 'exactly one active stage must be the won stage', 'won_stage_required')
  if (held.length && moveTo === undefined) return invalid('id', 'the stage still has opportunities', 'stage_has_opportunities')
  if (held.length) {
    const target = lists.stages.find(item => item.id === moveTo)
    if (!target || !target.active || target.is_won || target === stage) return invalid('move_to', 'move_to must be another active open stage', 'invalid_move_target')
    held.forEach(item => { item.stage = ref(lists.stages, target.id) })
  }
  stage.active = false
  return { status: 200, body: stage }
}

export function crmPreviewWrite(method, path, body) {
  if (path === '/api/v1/__mock/reset-crm') {
    settings = seedSettings()
    lists = seedLists()
    opportunities = seedOpportunities()
    calls = seedCalls()
    batches = []
    mappings = []
    closedAt = seedClosedAt()
    linkedConversations = new Map()
    for (const cb of resetListeners) cb()
    setSalesCrmPlan(false)
    setSalesCrmWin('order_confirmed')
    nextPropertyKey = 1
    return { status: 200, body: { reset: true } }
  }
  if (method === 'POST' && path === '/api/v1/__mock/crm-win-by-order') {
    setSalesCrmPlan(body.on === true, body.can_quote !== false)
    const linked = crmPreviewLead(2)
    if (body.on === true && linked && !linked.customer) linked.customer = { id: 2, name: 'مؤسسة النخيل' }
    return { status: 200, body: { on: body.on === true } }
  }
  const opportunityWrite = crmOpportunityWrite(method, path, body)
  if (opportunityWrite) return opportunityWrite
  const importWrite = crmImportWrite(method, path, body)
  if (importWrite) return importWrite
  if (method === 'PATCH' && path === '/api/v1/crm/settings') {
    if (body.revision !== settings.revision) return stale
    const values = body.preset ? { ...PRESETS[body.preset], preset: body.preset } : body.values
    const saved = { revision: settings.revision + 1, values: merge(settings.values, values) }
    // A definition patch sends the whole list: every record of the company then carries the new fields.
    if (values.lead_properties) {
      saved.values.lead_properties = values.lead_properties.map(withKeys)
      opportunities = opportunities.map(opportunity => ({
        ...opportunity,
        properties: propertiesOf(saved.values.lead_properties, valuesOf(opportunity.properties)),
      }))
    }
    settings = saved
    return { status: 200, body: dumpSettings() }
  }
  const stagesOrder = path === '/api/v1/crm/stages/order'
  if (method === 'POST' && stagesOrder) {
    lists.stages = body.ids.map((id, index) => ({ ...lists.stages.find(stage => stage.id === id), sequence: (index + 1) * 10 }))
      .concat(lists.stages.filter(stage => !body.ids.includes(stage.id)))
    return { status: 200, body: listPage(lists.stages) }
  }
  const row = path.match(/^\/api\/v1\/crm\/(stages|outcomes|lost-reasons|sources|packages)(?:\/(\d+))?$/)
  if (!row) return undefined
  const rows = lists[row[1]]
  if (row[1] === 'packages') return packageWrite(method, row[2] && Number(row[2]), rows, body)
  if (method === 'POST' && !row[2]) {
    const created = { id: Math.max(0, ...rows.map(item => item.id)) + 1, active: true, ...(row[1] === 'stages' ? { sequence: (rows.length + 1) * 10, is_won: false } : {}), ...(row[1] === 'outcomes' ? { lost_reason_id: null } : {}), ...(row[1] === 'lost-reasons' ? { protected: false } : {}), ...body }
    rows.push(created)
    return { status: 200, body: created }
  }
  const target = rows.find(item => item.id === Number(row[2]))
  if (method === 'DELETE' && row[1] === 'stages' && target) return stageArchive(target, body?.move_to)
  if (method === 'PATCH' && target) {
    if (body.is_won) rows.forEach(item => { item.is_won = false })
    Object.assign(target, body)
    return { status: 200, body: target }
  }
  return undefined
}

const invalid = (field, message, reason) => ({ status: 422, body: { code: 'invalid', message, field, ...(reason && { details: { reason } }) } })
const byOrder = () => (salesCrmWinByOrder() ? { status: 409, body: { code: 'conflict', message: 'this opportunity is won with an order', details: { reason: 'crm_win_by_order' } } } : undefined)
const closed = { status: 409, body: { code: 'conflict', message: 'the opportunity is closed' } }
const wonStage = () => lists.stages.find(stage => stage.is_won)
const firstStage = () => [...lists.stages].filter(stage => stage.active && !stage.is_won).sort((a, b) => a.sequence - b.sequence)[0]

function closeLost(lead, reasonId) {
  Object.assign(lead, { status: 'lost', active: false, lost_reason: ref(lists['lost-reasons'], reasonId), next_call_at: null })
}
function sell(lead, body) {
  const pack = lists.packages.find(item => item.id === body.package_id)
  if (!pack) return invalid('package_id', 'package does not exist')
  const discount = body.final_price < pack.price ? Math.round(((pack.price - body.final_price) * 100) / pack.price * 100) / 100 : 0
  if (body.discount_percent != null && Math.round(body.discount_percent * 100) / 100 !== discount) return invalid('discount_percent', 'the discount does not match the prices')
  if (discount > settings.values.discount_max_percent) return { status: 403, body: { code: 'forbidden', message: 'crm.discount.approve capability is required' } }
  closedAt.set(lead.id, iso(0))
  Object.assign(lead, {
    status: 'won', stage: ref(lists.stages, wonStage().id), package: { id: pack.id, name: pack.name }, list_price: pack.price,
    discount_percent: discount, final_price: body.final_price, expected_revenue: body.final_price, next_call_at: null, needs_manager: false,
  })
  return undefined
}
function followUp(lead) {
  const { followup_attempts: allowed, followup_interval_hours: hours, after_attempts: after } = settings.values
  lead.attempt_count += 1
  if (lead.attempt_count <= allowed) lead.next_call_at = iso(hours)
  else if (after === 'manager') Object.assign(lead, { next_call_at: null, needs_manager: true })
  else closeLost(lead, 2)
}

// The opportunity routes of the mock: they follow the server's rules (closed -> 409, duplicate phone -> 422,
// discount above the ceiling -> 403) and answer with the shapes of packages/contracts/src/crm.
function crmOpportunityWrite(method, path, body) {
  if (method === 'POST' && path === '/api/v1/crm/opportunities') {
    const phone = String(body.phone ?? '')
    if (!validPhone(phone)) return invalid('phone', 'invalid phone', 'invalid_phone')
    if (opportunities.some(item => phoneDigits(item.phone) === phoneDigits(phone))) return invalid('phone', 'duplicate phone', 'duplicate_phone')
    const created = withWinFlags({
      id: Math.max(0, ...opportunities.map(item => item.id)) + 1, contact_name: body.contact_name, phone, email: body.email ?? '', company_name: '', tags: [], notes: '',
      stage: ref(lists.stages, firstStage().id), user: mockUserRef('user_id' in body ? body.user_id : 2), source: ref(lists.sources, body.source_id),
      package: null, lost_reason: null, customer: null, status: 'pending', list_price: 0, discount_percent: 0, final_price: 0, expected_revenue: 0, probability: 0, attempt_count: 0,
      next_call_at: null, cycle: 0, recycle_at: null, needs_manager: false, active: true, created_at: iso(0), properties: propertiesOf(settings.values.lead_properties), references: [],
    })
    opportunities.unshift(created)
    return { status: 200, body: created }
  }
  const route = path.match(/^\/api\/v1\/crm\/opportunities\/(\d+)(?:\/(calls|won|lost|reopen|assign))?$/)
  if (!route) return undefined
  const lead = opportunities.find(item => item.id === Number(route[1]))
  if (!lead) return { status: 404, body: { code: 'not_found', message: 'Record does not exist' } }
  const action = route[2]
  if (method === 'PATCH' && !action) {
    if (lead.status !== 'pending') return closed
    if (body.phone !== undefined && !validPhone(body.phone)) return invalid('phone', 'invalid phone', 'invalid_phone')
    if (body.phone && opportunities.some(item => item.id !== lead.id && phoneDigits(item.phone) === phoneDigits(body.phone))) return invalid('phone', 'duplicate phone', 'duplicate_phone')
    if (body.email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(body.email)) return invalid('email', 'must be an email address', 'invalid_email')
    if ('notes' in body) return invalid('notes', 'field is not writable')
    const { stage_id: stageId, source_id: sourceId, properties, ...plain } = body
    if (body.probability !== undefined && (typeof body.probability !== 'number' || !(body.probability >= 0 && body.probability <= 100))) return invalid('probability', 'must be a number from 0 to 100')
    if (stageId && !lists.stages.some(stage => stage.id === stageId)) return invalid('stage_id', 'stage does not exist')
    if (stageId && lists.stages.find(stage => stage.id === stageId).is_won) return invalid('stage_id', 'an opportunity is won through the sale action')
    if (properties !== undefined) {
      const unknown = Object.keys(properties).filter(key => !lead.properties.some(field => field.key === key))
      if (unknown.length) return invalid('properties', 'unknown property')
    }
    Object.assign(lead, plain)
    if (stageId) lead.stage = ref(lists.stages, stageId)
    if ('source_id' in body) lead.source = ref(lists.sources, sourceId)
    if (properties !== undefined) lead.properties = lead.properties.map(field => (field.key in properties ? { ...field, value: properties[field.key] } : field))
    return { status: 200, body: lead }
  }
  if (method !== 'POST' || !action) return undefined
  if (action === 'reopen') {
    if (lead.status === 'won' || (lead.active && !lead.needs_manager)) return { status: 409, body: { code: 'conflict', message: 'only a lost or flagged opportunity can be reopened' } }
    Object.assign(lead, { status: 'pending', active: true, lost_reason: null, needs_manager: false, attempt_count: 0, next_call_at: null, cycle: lead.cycle + 1, stage: ref(lists.stages, firstStage().id) })
    return { status: 200, body: lead }
  }
  if (lead.status !== 'pending') return closed
  if (action === 'assign') {
    Object.assign(lead, { user: mockUserRef(body.user_id), attempt_count: 0, next_call_at: null, needs_manager: false })
    return { status: 200, body: lead }
  }
  if (action === 'lost') {
    if (!lists['lost-reasons'].some(reason => reason.id === body.lost_reason_id)) return invalid('lost_reason_id', 'lost reason does not exist')
    closeLost(lead, body.lost_reason_id)
    return { status: 200, body: lead }
  }
  if (action === 'won') return byOrder() ?? sell(lead, body) ?? { status: 200, body: lead }
  const outcome = lists.outcomes.find(item => item.id === body.outcome_id)
  if (!outcome) return invalid('outcome_id', 'outcome does not exist')
  const saleFields = body.package_id !== undefined
  if (saleFields && outcome.effect !== 'won') return invalid('package_id', 'only a sold outcome carries a package')
  const reasonId = body.lost_reason_id
  if (reasonId !== undefined && outcome.effect !== 'lost') return invalid('lost_reason_id', 'only a losing outcome carries a reason')
  if (reasonId !== undefined && !lists['lost-reasons'].some(reason => reason.id === reasonId && reason.active)) return invalid('lost_reason_id', 'lost reason does not exist')
  if (outcome.effect === 'lost' && !outcome.lost_reason_id && reasonId === undefined) return invalid('lost_reason_id', 'a losing outcome without a reason needs lost_reason_id')
  if (outcome.effect === 'won') {
    if (byOrder()) return byOrder()
    if (!saleFields) return invalid('package_id', 'a sold outcome needs a package and a final price')
    const refused = sell(lead, body)
    if (refused) return refused
  } else if (outcome.effect === 'lost') closeLost(lead, reasonId ?? outcome.lost_reason_id)
  else if (outcome.effect === 'follow_up') followUp(lead)
  const call = { id: Math.max(0, ...Object.values(calls).flat().map(item => item.id)) + 1, outcome: { id: outcome.id, name: outcome.name }, note: body.note ?? '', duration_minutes: body.duration_minutes ?? 0, user: mockUserRef(2), created_at: iso(0) }
  calls[lead.id] = [call, ...(calls[lead.id] ?? [])]
  return { status: 200, body: { call, opportunity: lead } }
}

// The dashboard of the mock user (id 2): his own block, and the manager block he holds every capability for.
// Counted from the opportunities, so a call recorded or a record imported in a spec moves the figures.
function dashboard() {
  const now = Date.now()
  const startOfDay = new Date().setHours(0, 0, 0, 0)
  const startOfMonth = new Date(new Date().getFullYear(), new Date().getMonth(), 1).getTime()
  const due = item => item.status === 'pending' && item.next_call_at !== null && Date.parse(item.next_call_at) <= now
  const thisMonth = item => Date.parse(item.created_at) >= startOfMonth
  const wonThisMonth = rows => {
    const won = rows.filter(item => item.status === 'won' && Date.parse(closedAt.get(item.id) ?? item.created_at) >= startOfMonth)
    return { count: won.length, value: won.reduce((sum, item) => sum + item.final_price, 0) }
  }
  const mine = opportunities.filter(item => item.user?.id === 2)
  const open = opportunities.filter(item => item.status === 'pending')
  const sources = [...lists.sources.map(source => ({ source_id: source.id, name: source.name })), { source_id: null, name: '' }]
  const agentIds = [...new Set(opportunities.filter(item => item.user).map(item => item.user.id))]
  // Conversion: records created this month per source (lost ones included) and the won among them.
  const created = source => opportunities.filter(item => thisMonth(item) && (item.source?.id ?? null) === source.source_id)
  return {
    agent: {
      due_now: mine.filter(due).length,
      new_today: mine.filter(item => Date.parse(item.created_at) >= startOfDay).length,
      won_this_month: wonThisMonth(mine),
    },
    manager: {
      unassigned: open.filter(item => item.user === null).length,
      needs_manager: open.filter(item => item.needs_manager).length,
      due_follow_ups: open.filter(due).length,
      won_this_month: wonThisMonth(opportunities),
      conversion_by_source: sources.map(source => ({ ...source, total: created(source).length, won: created(source).filter(item => item.status === 'won').length })).filter(source => source.total > 0),
      agents: agentIds.map(id => {
        const own = opportunities.filter(item => item.user?.id === id)
        return { user_id: id, name: USER_NAMES[id] ?? `#${id}`, open: own.filter(item => item.status === 'pending').length, won: wonThisMonth(own).count, due: own.filter(due).length }
      }),
    },
  }
}

// ----- imports: a tiny CSV reader and the rules of the intake service (phone, email, duplicates, mapping) -----
const fileExtension = /\.(csv|xlsx)$/i
function readRows(body) {
  const text = Buffer.from(body.content_base64 ?? '', 'base64').toString('utf8').replace(/^﻿/, '')
  const [header, ...lines] = text.split(/\r?\n/).filter(line => line.trim())
  if (!header) return undefined
  const columns = header.split(',').map(cell => cell.trim())
  return { columns, rows: lines.map(line => Object.fromEntries(line.split(',').map((cell, index) => [columns[index], cell.trim()]))) }
}
const phoneDigits = phone => phone.replace(/[\s-]/g, '').replace(/^(\+?966|0)/, '')
const validPhone = phone => /^(\+?966|0)?5\d{8}$/.test(phone.replace(/[\s-]/g, ''))

function judge(file, mapping) {
  const seen = new Set(opportunities.map(item => phoneDigits(item.phone)))
  return file.rows.map((row, index) => {
    const name = row[mapping.name] ?? ''
    const phone = row[mapping.phone] ?? ''
    const email = mapping.email ? (row[mapping.email] ?? '') : ''
    const notes = mapping.notes ? (row[mapping.notes] ?? '') : ''
    let reason = null
    if (!name) reason = 'missing_name'
    else if (!phone) reason = 'missing_phone'
    else if (!validPhone(phone)) reason = 'invalid_phone'
    else if (email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) reason = 'invalid_email'
    const duplicate = !reason && seen.has(phoneDigits(phone))
    if (!reason) seen.add(phoneDigits(phone))
    return { number: index + 2, name, phone, email, notes, reason, duplicate }
  })
}

// Both import routes check what the server checks first: the file, the mapping (or a saved profile), the source, the agent.
function prepareImport(body) {
  if (!fileExtension.test(body.file_name ?? '')) return { refused: invalid('file_name', 'the file must be a .csv or .xlsx file') }
  const file = readRows(body)
  if (!file) return { refused: invalid('file', 'the file is empty') }
  if (Boolean(body.mapping) === Boolean(body.mapping_profile)) return { refused: invalid('mapping', 'send a mapping or a mapping profile') }
  const profile = body.mapping_profile ? mappings.find(item => item.id === body.mapping_profile) : undefined
  if (body.mapping_profile && !profile) return { refused: { status: 404, body: { code: 'not_found', message: 'Record does not exist' } } }
  const mapping = body.mapping ?? Object.fromEntries(Object.entries(profile.columns).filter(([, column]) => column))
  const missing = Object.values(mapping).find(column => !file.columns.includes(column))
  if (missing) return { refused: invalid('mapping', `column '${missing}' is not in the file`) }
  if (!lists.sources.some(source => source.id === body.source_id)) return { refused: invalid('source_id', 'an active source is required') }
  const onImport = settings.values.distribution_mode === 'on_import'
  if (!onImport && body.user_id) return { refused: invalid('user_id', 'an agent is chosen only when distribution is set to on import') }
  if (onImport && !body.user_id) return { refused: invalid('user_id', 'choose the agent who takes this batch') }
  if (onImport && !USER_NAMES[body.user_id]) return { refused: invalid('user_id', 'the chosen agent cannot take opportunities') }
  return { checked: judge(file, mapping) }
}

function previewOf(checked) {
  const bad = checked.filter(item => item.reason)
  const duplicates = checked.filter(item => item.duplicate)
  return { new: checked.length - bad.length - duplicates.length, duplicate: duplicates.length, invalid: bad.length, invalid_rows: bad.map(item => ({ row: item.number, reason: item.reason })), duplicate_rows: duplicates.map(item => item.number) }
}

function commitImport(body, checked) {
  const agentId = body.user_id ?? (settings.values.distribution_mode === 'round_robin' ? settings.values.distribution_user_ids[0] ?? null : null)
  const fresh = checked.filter(item => !item.reason && !item.duplicate)
  let nextId = Math.max(0, ...opportunities.map(item => item.id))
  for (const item of fresh) {
    nextId += 1
    opportunities.unshift(withWinFlags({
      id: nextId, contact_name: item.name, phone: item.phone, email: item.email, company_name: '', tags: [], notes: item.notes, stage: ref(lists.stages, firstStage().id), user: mockUserRef(agentId),
      source: ref(lists.sources, body.source_id), package: null, lost_reason: null, customer: null, status: 'pending', list_price: 0, discount_percent: 0, final_price: 0,
      expected_revenue: 0, probability: 0, attempt_count: 0, next_call_at: null, cycle: 0, recycle_at: null, needs_manager: false, active: true, created_at: iso(0),
      properties: propertiesOf(settings.values.lead_properties), references: [],
    }))
  }
  const batch = {
    id: Math.max(0, ...batches.map(item => item.id)) + 1, file_name: body.file_name, user: mockUserRef(2), source: ref(lists.sources, body.source_id),
    created: fresh.length, duplicate: checked.filter(item => item.duplicate).length, invalid: checked.filter(item => item.reason).length,
    unassigned: agentId ? 0 : fresh.length, created_at: iso(0),
  }
  batches.unshift(batch)
  return batch
}

function crmImportWrite(method, path, body) {
  if (method === 'POST' && path === '/api/v1/crm/imports/columns') {
    if (!fileExtension.test(body.file_name ?? '')) return invalid('file_name', 'the file must be a .csv or .xlsx file')
    const file = readRows(body)
    if (!file) return invalid('file', 'the file is empty')
    if (!file.rows.length) return invalid('file', 'the file has no rows')
    return { status: 200, body: { columns: file.columns, rows: file.rows.length } }
  }
  if (method === 'POST' && (path === '/api/v1/crm/imports/preview' || path === '/api/v1/crm/imports')) {
    const prepared = prepareImport(body)
    if (prepared.refused) return prepared.refused
    return { status: 200, body: path.endsWith('/preview') ? previewOf(prepared.checked) : commitImport(body, prepared.checked) }
  }
  if (method === 'POST' && path === '/api/v1/crm/import-mappings') {
    if (mappings.some(item => item.name === body.name)) return { status: 409, body: { code: 'conflict', message: 'a mapping profile with this name already exists', field: 'name' } }
    const { name, phone, email = null, notes = null, package: pack = null } = body.columns
    const created = { id: Math.max(0, ...mappings.map(item => item.id)) + 1, name: body.name, columns: { name, phone, email, notes, package: pack } }
    mappings.push(created)
    return { status: 200, body: created }
  }
  const profile = path.match(/^\/api\/v1\/crm\/import-mappings\/(\d+)$/)
  if (method === 'DELETE' && profile) {
    const found = mappings.find(item => item.id === Number(profile[1]))
    if (!found) return { status: 404, body: { code: 'not_found', message: 'Record does not exist' } }
    mappings = mappings.filter(item => item !== found)
    return { status: 200, body: found }
  }
  return undefined
}
