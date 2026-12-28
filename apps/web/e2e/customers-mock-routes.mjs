// Part of the isolated UI mock stack: the routes of liwan_customers. One in-memory directory that follows the server's
// rules, so the directory, the create panel and the settings page can be exercised end to end:
//  - phones are E.164 (a national number starting with 0 is read in the settings' phone country, Saudi Arabia); a
//    phone that is not valid answers 422 `invalid_phone`;
//  - a create whose phone another customer holds answers 409 `conflict` with the candidates (name and last four digits)
//    until it is repeated with `create_new`;
//  - the party kinds setting decides which `is_company` a create may carry (422 `invalid` with `party_kind_not_allowed`);
//  - the settings carry a revision: a stale one answers 409 `conflict`; changing the sharing mode while customers exist
//    answers 409 `sharing_transfer_required`; removing a field, or an option of a selection or tags field, that
//    customers hold answers 409 `custom_field_values_exist` with the counts (`fields` and `options`) until the write
//    carries `confirm_field_removal`, which then clears the values;
//  - `owner_id` names one of the two employees of the mock's people list (422 on `owner_id`), filters the list and the export
//    (`none` for customers without one), and every change of it on an existing customer is kept for `GET .../history`;
//  - `is_company=true|false` on the list is a strict filter; `parent_id` must name a company customer (422 on `parent_id`);
//  - the settings countries (`/api/v1/customers/settings/countries`, `customers.manage` or `customers.settings.manage`) are a fixed list, and
//    `phone_country_id: null` means the main company's country (Saudi Arabia here);
//  - the pick list (`/api/v1/customers/pick`) answers a holder of `customers.read` or `sales.quotations.manage` with the
//    active customers' id, name, kind and the last four digits of the phone, by name and page;
//  - the cookie `mock_customers=branch` is a session of a branch manager: the settings answer `can_manage: false`;
//  - the privacy routes (`customers.erase`, `customers.privacy.export`): the preview mints a one-time token, the erase
//    needs it and the customer's exact name and renames the customer like the server, and the export is a small .xlsx
//    named by the server. The cookie `mock_customers_privacy` shapes the preview: `session` (the session does not cover
//    every branch), `records` (records the caller cannot reach) or `nohook` (an application without a hook).
import { capabilitiesForRequest } from './mock-capabilities.mjs'

export const CUSTOMERS_CAPABILITIES = ['customers.read', 'customers.manage', 'customers.export', 'customers.settings.manage', 'customers.erase', 'customers.privacy.export']

const RESET_PATH = '/api/v1/__mock/reset-customers'
const SETTINGS_PATH = '/api/v1/customers/settings'
const COUNTRIES_PATH = '/api/v1/customers/settings/countries'
const COUNTRIES = [
  { id: 63, code: 'AE', name: 'الإمارات العربية المتحدة' },
  { id: 191, code: 'SA', name: 'المملكة العربية السعودية' },
  { id: 65, code: 'EG', name: 'مصر' },
]
const MAIN_COMPANY_COUNTRY = COUNTRIES[1]
const LIST_PATH = '/api/v1/customers'
const PICK_PATH = '/api/v1/customers/pick'
// The applications' capabilities the pick list registers, beside `customers.read`.
const PICK_CAPABILITIES = ['customers.read', 'sales.quotations.manage']
const EXPORT_PATH = '/api/v1/customers/export'
// The employees a customer can be given to; they are the ones `/api/v1/people` answers in the mock stack.
const OWNERS = [{ id: 5, name: 'نورة الحربي', user_id: 5 }, { id: 6, name: 'سارة محمد', user_id: 6 }]
const AUTHOR = { id: 40, name: 'أحمد العتيبي' }
const E164 = /^\+[1-9]\d{6,14}$/
const COMPANY = { id: 1, name: 'ليوان' }
const PRIVACY_PATH = /^\/api\/v1\/customers\/(\d+)\/privacy\/(erase-preview|erase|export)$/
const XLSX_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
const TOKEN_TTL_SECONDS = 600
const NOT_COVERED = ['chatter_history', 'free_text_notes', 'stored_documents', 'backups', 'accounting_name_copies', 'inbox_provider_events']
const PRIVACY_ITEMS = [
  { key: 'customer', owner: 'liwan_customers', action: 'erase', count: 1 },
  { key: 'bank_accounts', owner: 'liwan_customers', action: 'erase', count: 1 },
  { key: 'crm_leads', owner: 'liwan_crm', action: 'erase', count: 3 },
  { key: 'inbox_messages', owner: 'liwan_inbox', action: 'erase', count: 12 },
  { key: 'finance_documents', owner: 'liwan_finance', action: 'retain', count: 4 },
  { key: 'inbox_consent', owner: 'liwan_inbox', action: 'retain', count: 1 },
]
const LIMITS = { max_properties: 20, max_options: 50, max_label: 100 }

const freshSettings = () => ({
  sharing: 'branch',
  party_kinds: 'both',
  auto_link_single_match: false,
  phone_country: { id: 191, code: 'SA', name: 'المملكة العربية السعودية' },
  fields: [
    { key: 'city', label: 'المدينة', type: 'char' },
    { key: 'vip', label: 'عميل مميز', type: 'boolean' },
    { key: 'tier', label: 'الفئة', type: 'selection', options: [{ key: 'gold', label: 'ذهبية' }, { key: 'silver', label: 'فضية' }] },
  ],
  field_limits: LIMITS,
  revision: 1,
})
/** One history entry of a change of owner; `id` orders the entries of one customer. */
function ownerChange(id, before, after, at) {
  return { id, author: AUTHOR, at, changes: [{ field: 'user_id', label: 'الموظف المسؤول', old: before?.name ?? '', new: after?.name ?? '', old_id: before?.user_id ?? null, new_id: after?.user_id ?? null }] }
}

const freshCustomers = () => [
  { id: 1, name: 'منى العتيبي', phone: '+966500000001', email: 'mona@example.com', is_company: false, parent: null, owner: OWNERS[0], created_at: '2026-03-12T08:00:00Z', history: [ownerChange(1, null, OWNERS[0], '2026-06-15T07:45:00Z')], active: true, company: COMPANY, values: { city: 'الرياض', vip: true, tier: 'gold' } },
  { id: 2, name: 'مؤسسة النخيل', phone: '+966500000002', email: null, is_company: true, parent: null, owner: null, created_at: '2026-04-02T08:00:00Z', history: [], active: true, company: null, values: { city: 'جدة' }, external_ref: 'CUS-0002', legal_name: 'مؤسسة النخيل للتجارة', tax_number: '300000000000003', commercial_registration: '1010000002', has_logo: true, address: { street: 'طريق الملك فهد', street2: null, city: 'جدة', zip: '21442', country: { id: 191, name: 'المملكة العربية السعودية' } } },
  { id: 3, name: 'خالد الشهري', phone: '+966500000001', email: null, is_company: false, parent: null, owner: OWNERS[1], created_at: '2026-04-18T08:00:00Z', history: [], active: true, company: COMPANY, values: {} },
  { id: 4, name: 'سارة الحربي', phone: null, email: 'sara@example.com', is_company: false, parent: { id: 2, name: 'مؤسسة النخيل' }, owner: null, created_at: '2026-05-20T08:00:00Z', history: [], active: false, company: COMPANY, values: {} },
]
let settings = freshSettings()
let customers = freshCustomers()
let nextId = 10
let privacyTokens = new Map()

/** An active customer of the directory, for the mocks of the applications that pick one. */
export const findMockCustomer = id => customers.find(customer => customer.id === id && customer.active)

/** One page of the pick list: active customers only, `q` on the name, `limit` and `offset`. */
export function customerPickPage(url) {
  const q = (url.searchParams.get('q') ?? '').trim().toLowerCase()
  const offset = Math.max(0, Number(url.searchParams.get('offset') ?? 0) || 0)
  const limit = Math.max(1, Number(url.searchParams.get('limit') ?? 50) || 50)
  const matches = customers.filter(customer => customer.active && (!q || customer.name.toLowerCase().includes(q)))
  const items = matches.slice(offset, offset + limit).map(customer => ({ id: customer.id, name: customer.name, is_company: customer.is_company, phone_last4: customer.phone ? customer.phone.slice(-4) : null }))
  return { items, total: matches.length }
}

const refusal = (status, code, message, extra = {}) => ({ status, body: { code, message, ...extra } })

/** The E.164 form of what the user typed, or null when it is not a valid number. */
function normalisePhone(raw) {
  const compact = String(raw).replace(/[\s-]/g, '')
  const international = compact.startsWith('00') ? `+${compact.slice(2)}` : compact.startsWith('0') ? `+966${compact.slice(1)}` : compact
  return E164.test(international) ? international : null
}

function emptyValue(type) {
  return type === 'tags' ? [] : type === 'boolean' ? false : null
}

const EMPTY_ADDRESS = { street: null, street2: null, city: null, zip: null, country: null }

function dump(customer) {
  const { values, history: _history, ...rest } = customer
  return {
    external_ref: null, legal_name: null, tax_number: null, commercial_registration: null, has_logo: false,
    ...rest, address: { ...EMPTY_ADDRESS, ...rest.address }, erased: isErased(customer), properties: settings.fields.map(field => ({ ...field, value: field.key in values ? values[field.key] : emptyValue(field.type) })) }
}

const IDENTITY_LIMITS = { external_ref: 64, legal_name: 256, tax_number: 32, commercial_registration: 32 }
const ADDRESS_KEYS = ['street', 'street2', 'city', 'zip']
const ADDRESS_LIMIT = 128
const isLogo = value => value !== null && typeof value === 'object' && !Array.isArray(value)
  && Object.keys(value).every(key => ['name', 'mimetype', 'data'].includes(key))
  && typeof value.name === 'string' && value.name.trim() !== '' && ['image/jpeg', 'image/png'].includes(value.mimetype)
  && typeof value.data === 'string' && value.data !== ''

/** Whether the identity value of a key (as the body gives it) sets something rather than clears it. */
function givesValue(key, value) {
  if (key === 'address') return value !== null && typeof value === 'object' && Object.values(value).some(part => part !== null && part !== '' && !(typeof part === 'string' && !part.trim()))
  if (key === 'logo') return value !== null
  return typeof value === 'string' ? value.trim() !== '' : value !== null
}

/**
 * The identity keys of a write as stored, or the 422 the server answers. `parent` is the parent the customer has after the
 * write. A contact that keeps its parent takes none of them, null included (clearing one reaches the parent's through the
 * stock sync); a party given its first parent in this write may only clear them; a new contact takes none. A reference
 * already used by another customer is refused on its field.
 */
function parseIdentity(body, current, parent) {
  const stored = {}
  const keys = [...Object.keys(IDENTITY_LIMITS), 'address', 'logo'].filter(key => key in body)
  const becomesContact = parent && current.id !== null && !current.parent
  const refused = parent ? keys.filter(key => !becomesContact || givesValue(key, body[key])) : []
  if (refused.length) return { failure: refusal(422, 'invalid', `${refused[0]} is only for a commercial party`, { field: refused[0] }) }
  for (const key of Object.keys(IDENTITY_LIMITS)) {
    if (!(key in body)) continue
    const value = body[key]
    if (value !== null && typeof value !== 'string') return { failure: refusal(422, 'invalid', `${key} is not valid`, { field: key }) }
    const text = value === null ? '' : value.trim()
    if (text.length > IDENTITY_LIMITS[key]) return { failure: refusal(422, 'invalid', `${key} is too long`, { field: key }) }
    if (key === 'external_ref' && text && customers.some(other => other.id !== current.id && other.external_ref === text)) {
      return { failure: refusal(422, 'invalid', 'this external reference is already used by another customer', { field: key }) }
    }
    stored[key] = text || null
  }
  if ('address' in body) {
    const address = body.address
    if (address === null || typeof address !== 'object' || Array.isArray(address)) return { failure: refusal(422, 'invalid', 'address is not valid', { field: 'address' }) }
    const next = { ...EMPTY_ADDRESS, ...current.address }
    for (const [key, value] of Object.entries(address)) {
      if (ADDRESS_KEYS.includes(key)) {
        if (value !== null && (typeof value !== 'string' || value.length > ADDRESS_LIMIT)) return { failure: refusal(422, 'invalid', `address.${key} is not valid`, { field: `address.${key}` }) }
        next[key] = (value ?? '').trim() || null
      } else if (key === 'country_id') {
        const country = value === null ? null : COUNTRIES.find(candidate => candidate.id === value)
        if (value !== null && !country) return { failure: refusal(422, 'invalid', 'address.country_id is not valid', { field: 'address.country_id' }) }
        next.country = country ? { id: country.id, name: country.name } : null
      } else {
        return { failure: refusal(422, 'unknown_field', `field address.${key} is not writable`, { field: `address.${key}` }) }
      }
    }
    stored.address = next
  }
  if ('logo' in body) {
    if (body.logo !== null && !isLogo(body.logo)) return { failure: refusal(422, 'invalid', 'logo is not valid', { field: 'logo' }) }
    stored.has_logo = body.logo !== null
  }
  return { stored }
}

/** The owner an `owner_id` names: null clears it; anyone but an employee of the list is refused on the field. */
function resolveOwner(ownerId) {
  if (ownerId === null) return { ref: null }
  const owner = OWNERS.find(candidate => candidate.user_id === ownerId)
  return owner ? { ref: owner } : { failure: refusal(422, 'invalid', 'the responsible employee is not valid', { field: 'owner_id' }) }
}

function matches(customer, url) {
  const ownerId = url.searchParams.get('owner_id')
  if (ownerId !== null && (ownerId === 'none' ? customer.owner !== null : customer.owner?.user_id !== Number(ownerId))) return false
  const q = (url.searchParams.get('q') ?? '').trim().toLowerCase()
  const archived = url.searchParams.get('archived') === 'true'
  if (customer.active === archived) return false
  const company = url.searchParams.get('is_company')
  if (company !== null && customer.is_company !== (company === 'true')) return false
  return !q || [customer.name, customer.phone, customer.email].some(value => value && value.toLowerCase().includes(q))
}

/** The parent a `parent_id` names: null clears it; anything but a company customer is refused on the field. */
function resolveParent(parentId) {
  if (parentId === undefined || parentId === null) return { ref: null }
  const company = customers.find(candidate => candidate.id === parentId && candidate.is_company)
  if (!company) return { failure: refusal(422, 'invalid', 'the parent must be a company customer', { field: 'parent_id' }) }
  return { ref: { id: company.id, name: company.name } }
}

function create(body) {
  const unknown = Object.keys(body).find(key => !['name', 'phone', 'email', 'is_company', 'parent_id', 'owner_id', 'properties', 'create_new', ...Object.keys(IDENTITY_LIMITS), 'address', 'logo'].includes(key))
  if (unknown) return refusal(422, 'unknown_field', `field ${unknown} is not writable`, { field: unknown })
  if (typeof body.name !== 'string' || !body.name.trim()) return refusal(422, 'invalid', 'a name is required', { field: 'name' })
  const isCompany = body.is_company === true
  if ((settings.party_kinds === 'individuals' && isCompany) || (settings.party_kinds === 'companies' && !isCompany && !body.parent_id)) {
    return refusal(422, 'invalid', 'this party kind is not allowed', { field: 'is_company', details: { reason: 'party_kind_not_allowed' } })
  }
  const phone = body.phone ? normalisePhone(body.phone) : null
  if (body.phone && !phone) return refusal(422, 'invalid_phone', 'the phone number is not valid', { field: 'phone' })
  const sharing = phone ? customers.filter(customer => customer.phone === phone) : []
  if (sharing.length && !body.create_new) {
    return refusal(409, 'conflict', 'customers share this phone', { details: { candidates: sharing.map(customer => ({ id: customer.id, name: customer.name, phone_last4: customer.phone.slice(-4) })) } })
  }
  const parent = resolveParent(body.parent_id)
  if (parent.failure) return parent.failure
  const identity = parseIdentity(body, { id: null, parent: null, address: {} }, parent.ref)
  if (identity.failure) return identity.failure
  const owner = resolveOwner(body.owner_id ?? null)
  if (owner.failure) return owner.failure
  const customer = {
    ...identity.stored,
    id: nextId++, name: body.name.trim(), phone, email: body.email ?? null, is_company: isCompany, parent: parent.ref, owner: owner.ref, created_at: new Date().toISOString(), history: [], active: true,
    company: settings.sharing === 'establishment' ? null : COMPANY, values: body.properties ?? {},
  }
  customers = [...customers, customer]
  return { status: 201, body: dump(customer) }
}

/** Whether a customer holds any company identity value: a reference, legal name, tax or registration number, address or logo. */
function holdsIdentity(customer) {
  const { street, street2, city, zip, country } = { ...EMPTY_ADDRESS, ...customer.address }
  return Boolean(customer.has_logo || country || [customer.external_ref, customer.legal_name, customer.tax_number, customer.commercial_registration, street, street2, city, zip].some(Boolean))
}

function patch(customer, body) {
  if ('phone' in body && body.phone) {
    const phone = normalisePhone(body.phone)
    if (!phone) return refusal(422, 'invalid_phone', 'the phone number is not valid', { field: 'phone' })
    body = { ...body, phone }
  }
  const { properties, parent_id: parentId, owner_id: ownerId, logo: _logo, address: _address, ...identity } = body
  const parent = parentId === undefined ? { ref: customer.parent } : resolveParent(parentId)
  if (parent.failure) return parent.failure
  const parsed = parseIdentity(body, customer, parent.ref)
  if (parsed.failure) return parsed.failure
  const owner = ownerId === undefined ? { ref: customer.owner } : resolveOwner(ownerId)
  if (owner.failure) return owner.failure
  for (const key of Object.keys(IDENTITY_LIMITS)) delete identity[key]
  if (parent.ref && !customer.parent && holdsIdentity({ ...customer, ...parsed.stored })) {
    return refusal(422, 'invalid', 'clear the company identity before making this customer a contact', { field: 'parent_id' })
  }
  customer.parent = parent.ref
  if (owner.ref?.user_id !== customer.owner?.user_id) {
    customer.history = [ownerChange(customer.history.length + 1, customer.owner, owner.ref, new Date().toISOString()), ...customer.history]
    customer.owner = owner.ref
  }
  Object.assign(customer, identity, parsed.stored, { values: { ...customer.values, ...(properties ?? {}) } })
  return { status: 200, body: dump(customer) }
}

function csv(list) {
  const rows = list.map(customer => [customer.name, customer.phone ?? '', customer.email ?? ''].join(','))
  return `﻿name,phone,email\n${rows.join('\n')}\n`
}

function valuesHeld(key) {
  return customers.filter(customer => customer.values[key] !== undefined && customer.values[key] !== null && customer.values[key] !== false).length
}

const holdsOption = (value, key) => Array.isArray(value) ? value.includes(key) : value === key

/** The options a new definition drops from a field that stays, with the customers that still hold each one. */
function removedOptionsHeld(definition) {
  return definition.flatMap((field) => {
    const before = settings.fields.find(candidate => candidate.key === field.key)
    const kept = new Set((field.options ?? []).map(option => option.key).filter(Boolean))
    return (before?.options ?? [])
      .filter(option => !kept.has(option.key))
      .map(option => ({ field_key: before.key, field_label: before.label, key: option.key, label: option.label, count: customers.filter(customer => holdsOption(customer.values[before.key], option.key)).length }))
      .filter(entry => entry.count > 0)
  })
}

function clearOption(customer, entry) {
  const value = customer.values[entry.field_key]
  if (Array.isArray(value)) customer.values[entry.field_key] = value.filter(key => key !== entry.key)
  else if (value === entry.key) delete customer.values[entry.field_key]
}

const isErased = customer => customer.name === `Erased customer ${customer.id}`

/** The blockers the cookie asks for; none by default. */
function privacyBlockers(cookie) {
  const mode = /(?:^|;\s*)mock_customers_privacy=(session|records|nohook)(?:;|$)/.exec(cookie ?? '')?.[1]
  if (mode === 'session') return { reach: { shared: true, covers_all: false }, incomplete: [{ key: 'crm_leads', owner: 'liwan_crm', reason: 'session_does_not_cover_every_company' }, { key: 'inbox_messages', owner: 'liwan_inbox', reason: 'session_does_not_cover_every_company' }], extra: [] }
  if (mode === 'records') return { reach: { shared: false, covers_all: true }, incomplete: [{ key: 'crm_leads', owner: 'liwan_crm', reason: 'caller_cannot_reach_all_records' }], extra: [] }
  if (mode === 'nohook') return { reach: { shared: false, covers_all: true }, incomplete: [{ key: 'sale.order', owner: 'sale', reason: 'application_has_no_hook' }], extra: [{ key: 'sale.order', owner: 'sale', action: 'unhandled', count: 2, complete: false }] }
  return { reach: { shared: false, covers_all: true }, incomplete: [], extra: [] }
}

function privacyPreview(customer, cookie) {
  const blocked = privacyBlockers(cookie)
  const flagged = new Set(blocked.incomplete.map(entry => entry.key))
  const token = `mock-token-${customer.id}-${privacyTokens.size + 1}`
  privacyTokens.set(token, customer.id)
  return {
    status: 200,
    body: {
      customer: { id: customer.id, erased: isErased(customer) },
      items: [...PRIVACY_ITEMS.map(item => ({ ...item, complete: !flagged.has(item.key) })), ...blocked.extra],
      incomplete: blocked.incomplete,
      empty_models: [],
      not_covered: NOT_COVERED,
      reach: blocked.reach,
      token,
      expires_in: TOKEN_TTL_SECONDS,
    },
  }
}

function privacyErase(customer, body, cookie) {
  const today = new Date().toISOString().slice(0, 10)
  const receivedOn = body.received_on ?? today
  const received = new Date(`${receivedOn}T00:00:00Z`)
  if (Number.isNaN(received.getTime()) || received.toISOString().slice(0, 10) !== receivedOn || receivedOn > today) return refusal(422, 'invalid', 'received_on must be YYYY-MM-DD and not after today', { field: 'received_on' })
  if (isErased(customer)) return { status: 200, body: { customer_id: customer.id, erased: false, request_id: null, items: [], received_on: null, reply_due: null, retained: [] } }
  const blocked = privacyBlockers(cookie)
  if (blocked.incomplete.length) return refusal(409, 'erase_incomplete', 'the caller cannot reach every record to erase', { details: { incomplete: blocked.incomplete } })
  if (privacyTokens.get(body.token) !== customer.id) return refusal(422, 'invalid_token', 'the token is not valid: preview the erase again')
  if (body.confirmation !== customer.name) return refusal(422, 'invalid', 'the confirmation must be the customer name', { field: 'confirmation' })
  if (typeof body.reason !== 'string' || !body.reason.trim() || body.reason.length > 500) return refusal(422, 'invalid', 'reason is required', { field: 'reason' })
  privacyTokens.delete(body.token)
  Object.assign(customer, { name: `Erased customer ${customer.id}`, phone: null, email: null, values: {} })
  return { status: 200, body: { customer_id: customer.id, erased: true, request_id: customer.id, items: PRIVACY_ITEMS.filter(item => item.action === 'erase').map(({ key, count }) => ({ key, count })), received_on: receivedOn, reply_due: new Date(received.getTime() + 30 * 86400000).toISOString().slice(0, 10), retained: PRIVACY_ITEMS.filter(item => item.action === 'retain' && item.count > 0).map(item => item.key) } }
}

function updateSettings(body, manage) {
  if (!manage) return refusal(403, 'forbidden', 'only the main company manages these settings')
  if (body.revision !== settings.revision) return refusal(409, 'conflict', 'Customer settings changed; reload before saving')
  if (body.sharing && body.sharing !== settings.sharing && customers.length) {
    return refusal(409, 'sharing_transfer_required', 'customers exist', { field: 'sharing' })
  }
  const next = { ...settings }
  if (body.sharing) next.sharing = body.sharing
  if (body.party_kinds) next.party_kinds = body.party_kinds
  if ('phone_country_id' in body) next.phone_country = body.phone_country_id === null ? MAIN_COMPANY_COUNTRY : COUNTRIES.find(country => country.id === body.phone_country_id) ?? next.phone_country
  if (body.fields) {
    const keptKeys = new Set(body.fields.map(field => field.key).filter(Boolean))
    const removed = settings.fields.filter(field => !keptKeys.has(field.key))
    const held = removed.map(field => ({ key: field.key, label: field.label, count: valuesHeld(field.key) })).filter(entry => entry.count > 0)
    const heldOptions = removedOptionsHeld(body.fields)
    if ((held.length || heldOptions.length) && body.confirm_field_removal !== true) {
      return refusal(409, 'custom_field_values_exist', 'customers hold values for the removed fields or options', { details: { fields: held, options: heldOptions } })
    }
    for (const entry of heldOptions) for (const customer of customers) clearOption(customer, entry)
    next.fields = body.fields.map((field, index) => ({
      ...field,
      key: field.key ?? `field_${settings.revision}_${index}`,
      ...(field.options ? { options: field.options.map((option, at) => ({ ...option, key: option.key ?? `option_${at}` })) } : {}),
    }))
    for (const field of removed) for (const customer of customers) delete customer.values[field.key]
  }
  settings = { ...next, revision: settings.revision + 1 }
  return { status: 200, body: { ...settings, can_manage: manage } }
}

/** Answers a customers request and returns true; any other path is not this stub's and returns false. */
export async function handleCustomers(req, res, path, url, { json, readBody }) {
  if (path === RESET_PATH && req.method === 'POST') {
    settings = freshSettings()
    customers = freshCustomers()
    nextId = 10
    privacyTokens = new Map()
    json(res, 200, {})
    return true
  }
  const record = path.match(/^\/api\/v1\/customers\/(\d+)(?:\/(archive|restore|history))?$/)
  const privacy = path.match(PRIVACY_PATH)
  if (path === PICK_PATH && req.method === 'GET') {
    const pickCaps = capabilitiesForRequest(req.headers.cookie, PICK_CAPABILITIES)
    if (pickCaps.length) json(res, 200, customerPickPage(url))
    else json(res, 403, { code: 'forbidden', message: 'forbidden' })
    return true
  }
  const known = privacy || path === LIST_PATH || path === COUNTRIES_PATH || path === EXPORT_PATH || path === SETTINGS_PATH || record
  if (!known) return false
  const caps = capabilitiesForRequest(req.headers.cookie, CUSTOMERS_CAPABILITIES)
  const branchManager = /(?:^|;\s*)mock_customers=branch(?:;|$)/.test(req.headers.cookie ?? '')
  const need = capability => {
    if (caps.includes(capability)) return true
    json(res, 403, { code: 'forbidden', message: 'forbidden' })
    return false
  }
  let body = {}
  if (req.method === 'POST' || req.method === 'PATCH') {
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
  }
  const send = result => json(res, result.status, result.body)

  if (privacy) {
    const [, privacyId, route] = privacy
    const subject = customers.find(candidate => candidate.id === Number(privacyId))
    if (req.method !== 'POST') return false
    if (!need(route === 'export' ? 'customers.privacy.export' : 'customers.erase')) return true
    if (!subject) send(refusal(404, 'not_found', 'not found'))
    else if (route === 'erase-preview') send(privacyPreview(subject, req.headers.cookie))
    else if (route === 'erase') send(privacyErase(subject, body, req.headers.cookie))
    else if (typeof body.reason !== 'string' || !body.reason.trim()) send(refusal(422, 'invalid', 'reason is required', { field: 'reason' }))
    else {
      res.writeHead(200, { 'content-type': XLSX_TYPE, 'content-disposition': `attachment; filename="customer-${subject.id}-personal-data.xlsx"`, 'cache-control': 'private, no-store' })
      res.end(Buffer.from('PK mock workbook'))
    }
    return true
  }

  if (path === SETTINGS_PATH) {
    if (req.method === 'GET') {
      if (!caps.includes('customers.read') && !caps.includes('customers.settings.manage')) {
        json(res, 403, { code: 'forbidden', message: 'forbidden' })
        return true
      }
      json(res, 200, { ...settings, can_manage: caps.includes('customers.settings.manage') && !branchManager })
      return true
    }
    if (req.method === 'PATCH' && need('customers.settings.manage')) send(updateSettings(body, !branchManager))
    return true
  }
  if (path === COUNTRIES_PATH && req.method === 'GET') {
    if (caps.includes('customers.manage') || need('customers.settings.manage')) json(res, 200, { items: COUNTRIES, total: COUNTRIES.length })
    return true
  }
  if (path === EXPORT_PATH && req.method === 'GET') {
    if (!need('customers.export')) return true
    res.writeHead(200, { 'content-type': 'text/csv; charset=utf-8', 'content-disposition': 'attachment; filename="customers-2026-11-13.csv"', 'cache-control': 'no-store' })
    res.end(csv(customers.filter(customer => matches(customer, url))))
    return true
  }
  if (path === LIST_PATH && req.method === 'GET') {
    if (!need('customers.read')) return true
    const found = customers.filter(customer => matches(customer, url))
    const limit = Number(url.searchParams.get('limit') ?? 25)
    const offset = Number(url.searchParams.get('offset') ?? 0)
    json(res, 200, { items: found.slice(offset, offset + limit).map(dump), total: found.length })
    return true
  }
  if (path === LIST_PATH && req.method === 'POST') {
    if (need('customers.manage')) send(create(body))
    return true
  }
  if (!record) return false
  const customer = customers.find(candidate => candidate.id === Number(record[1]))
  if (record[2] === 'history') {
    if (req.method !== 'GET') return false
    if (!need('customers.read')) return true
    const limit = Number(url.searchParams.get('limit') ?? 25)
    const offset = Number(url.searchParams.get('offset') ?? 0)
    if (!customer) send(refusal(404, 'not_found', 'not found'))
    else send({ status: 200, body: { items: customer.history.slice(offset, offset + limit), total: customer.history.length } })
    return true
  }
  if (record[2] === 'archive' || record[2] === 'restore') {
    if (req.method !== 'POST' || !need('customers.manage')) return req.method === 'POST'
    if (!customer) send(refusal(404, 'not_found', 'not found'))
    else { customer.active = record[2] === 'restore'; send({ status: 200, body: dump(customer) }) }
    return true
  }
  if (req.method === 'GET' && need('customers.read')) {
    send(customer ? { status: 200, body: dump(customer) } : refusal(404, 'not_found', 'not found'))
    return true
  }
  if (req.method === 'PATCH' && need('customers.manage')) {
    send(customer ? patch(customer, body) : refusal(404, 'not_found', 'not found'))
    return true
  }
  return false
}
