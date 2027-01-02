// Part of the isolated UI mock stack: the healthcare settings of the working company and its two branch switches
// (`liwan_healthcare`). `mock_company=branch` works in a branch company, where `patient_sharing` is refused.
// `mock_healthcare=conflict` answers every settings write with 409 and `mock_healthcare=invalid` with a 422 naming the
// first field sent. POST `/api/v1/__mock/reset-healthcare` restores the never-saved state.
import { capabilitiesForRequest, featuresOffForRequest, optInGrantForRequest } from './mock-capabilities.mjs'

const SETTINGS_PATH = '/api/v1/healthcare/settings'
const SWITCH_PATHS = {
  '/api/v1/healthcare/branch-strictness': 'healthcare',
  '/api/v1/healthcare/records/branch-strictness': 'healthcare_records',
}
const DEFAULTS = {
  patient_sharing: 'establishment', file_number_prefix: 'P', identity_required: 'optional', record_visibility: 'care_team',
  break_glass: true, confidential_presence: 'hidden', walk_in_encounters: true, finish_requires_signed_note: true,
  finish_requires_diagnosis: false, unsigned_note_reminder_hours: 24, visiting_note_policy: 'supervisor_signature',
  expired_license_policy: 'warn', prescription_valid_days: 30, clinical_retention_years: 10,
}
const OPTIONS = {
  patient_sharing: ['establishment', 'branch'], identity_required: ['required', 'optional'],
  record_visibility: ['care_team', 'specialty', 'company'], confidential_presence: ['hidden', 'shown'],
  visiting_note_policy: ['supervisor_signature', 'account_required'], expired_license_policy: ['warn', 'blocked'],
  unsigned_note_reminder_hours: { min: 0, max: 720 }, prescription_valid_days: { min: 1, max: 365 },
  clinical_retention_years: { min: 1, max: 50 }, file_number_prefix: { pattern: '[A-Z0-9]{1,10}', max_length: 10 },
}

const seed = () => ({ values: { ...DEFAULTS }, revision: 0, strict: { healthcare: false, healthcare_records: true } })
let state = seed()

const cookieHas = (req, name, value) => new RegExp(`(?:^|;\\s*)${name}=${value}(?:;|$)`).test(req.headers.cookie ?? '')

/** What `/me` answers for a session that works in a branch company. */
export function branchSessionOverrides(cookieHeader) {
  return /(?:^|;\s*)mock_company=branch(?:;|$)/.test(cookieHeader ?? '')
    ? { is_root_company: false, company: { id: 3, name: 'فرع جدة' }, companies: [{ id: 1, name: 'LiwanOS' }, { id: 3, name: 'فرع جدة' }] }
    : {}
}

export async function handleHealthcare(req, res, path, { json, readBody }) {
  if (req.method === 'POST' && path === '/api/v1/__mock/reset-healthcare') {
    state = seed()
    res.writeHead(204)
    res.end()
    return true
  }
  const scope = SWITCH_PATHS[path]
  if (path !== SETTINGS_PATH && !scope) return false
  const held = capabilitiesForRequest(req.headers.cookie, []).filter(key => key.startsWith('healthcare.'))
  const enabled = Boolean(optInGrantForRequest(req.headers.cookie)?.features.includes('healthcare.enabled'))
    && !featuresOffForRequest(req.headers.cookie).includes('healthcare.enabled')
  const manages = held.includes('healthcare.settings.manage')
  const refuse = (status, code, message, field) => { json(res, status, { code, message, ...(field ? { field } : {}) }); return true }
  // Any healthcare capability reads the settings; the switches and every write take the settings capability.
  if (!enabled || !held.length || ((req.method !== 'GET' || scope) && !manages)) return refuse(403, 'forbidden', 'forbidden')
  const answer = (body) => { json(res, 200, body); return true }
  const settings = () => ({ values: state.values, defaults: DEFAULTS, options: OPTIONS, revision: state.revision })
  if (req.method === 'GET') return answer(scope ? { scope, enabled: state.strict[scope] } : settings())
  if (req.method !== 'PATCH') return refuse(405, 'invalid', 'method')
  const body = JSON.parse(await readBody(req) || '{}')
  if (scope) {
    state.strict[scope] = body.enabled
    return answer({ scope, enabled: body.enabled })
  }
  if (cookieHas(req, 'mock_healthcare', 'conflict') || body.revision !== state.revision) return refuse(409, 'conflict', 'healthcare settings changed; reload before saving')
  if (cookieHas(req, 'mock_healthcare', 'invalid')) return refuse(422, 'invalid', 'rejected by the mock', Object.keys(body.values)[0])
  if ('patient_sharing' in body.values && cookieHas(req, 'mock_company', 'branch')) return refuse(403, 'forbidden', 'this setting is changed from the root company', 'patient_sharing')
  state = { ...state, values: { ...state.values, ...body.values }, revision: state.revision + 1 }
  return answer(settings())
}
