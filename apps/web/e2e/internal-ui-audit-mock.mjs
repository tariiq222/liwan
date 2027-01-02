#!/usr/bin/env node
import http from 'node:http'
import { searchFolded } from '../app/utils/searchFold.ts'
import { projectsPreviewData } from './projects-ui-preview-data.mjs'
import { pmoPreviewData } from './pmo-ui-preview-data.mjs'
import { moduleUiCapabilities, moduleUiPreviewData } from './module-ui-preview-data.mjs'
import { hrPayrollPreviewWrite } from './hr-payroll-ui-preview-data.mjs'
import { financeGapsPreview } from './finance-documents-ui-preview-data.mjs'
import { capabilitiesForRequest, featuresOffForRequest, optInGrantForRequest } from './mock-capabilities.mjs'
import { hrInsurancePreviewWrite, hrShiftRequestsPreviewWrite, hrShiftRosterPreviewWrite, hrWarningsPreviewWrite } from './hr-areas-ui-preview-data.mjs'
import { crmPreviewWrite } from './crm-ui-preview-data.mjs'
import { INBOX_CAPABILITIES, INBOX_FEATURES, inboxPreviewData, resetInboxPreview } from './inbox-ui-preview-data.mjs'
import { handleCommercial } from './commercial-mock-routes.mjs'
import { handlePublicAppointments } from './appointments-mock-routes.mjs'
import { handleFeedbackIntake } from './feedback-mock-routes.mjs'
import { baselineGateCheck, handleBaselines } from './pmo-baseline-mock-routes.mjs'
import { handleChanges } from './pmo-change-mock-routes.mjs'
import { handleEvm } from './pmo-evm-mock-routes.mjs'
import { CUSTOMERS_CAPABILITIES, handleCustomers } from './customers-mock-routes.mjs'
import { handleProducts, PRODUCTS_CAPABILITIES } from './products-mock-routes.mjs'
import { handleIntegrations, INTEGRATIONS_MANAGE, INTEGRATIONS_READ } from './integrations-mock-routes.mjs'
import { handlePublicSales, handleSales, SALES_CAPABILITIES } from './sales-mock-routes.mjs'
import { handleInventory, INVENTORY_CAPABILITIES } from './inventory-mock-routes.mjs'
import { handlePayments, handlePublicPayments, PAYMENTS_LINKS_MANAGE, PAYMENTS_MANAGE, PAYMENTS_ORDERS_READ, PAYMENTS_REFUND, PAYMENTS_SETTINGS_MANAGE } from './payments-mock-routes.mjs'
import { handleMessageTemplates, MAIL_TEMPLATES_MANAGE } from './message-templates-mock-routes.mjs'
import { branchSessionOverrides, handleHealthcare } from './healthcare-mock-routes.mjs'
import { handleSsrFixtures, hasFixtureSession } from './ssr-fixture-sessions.mjs'
import crypto from 'node:crypto'
import { URL } from 'node:url'

// The three row exports (CRM, customers, conversations) refuse like the server when the filters keep more rows than one file
// carries. The cookie `mock_export=too_large` switches that on for a spec.
const EXPORT_PATHS = new Set(['/api/v1/crm/export', '/api/v1/customers/export', '/api/v1/inbox/conversations/export.csv', '/api/v1/sales/reports/export'])
const EXPORT_TOO_LARGE = { code: 'export_too_large', message: 'the filters keep more rows than one file carries', details: { rows: 61000, max_rows: 50000 } }

const PORT = Number(process.env.MOCK_PORT || 4388)
const SESSION = 'liwan-ui-mock'
const WS_MAGIC = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
// Deterministic local asset for the two employee records in the screenshot fixture.
const HR_FIXTURE_AVATAR = '<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128"><rect width="128" height="128" rx="64" fill="#e2e8f0"/><circle cx="64" cy="46" r="22" fill="#64748b"/><path d="M24 120c0-27 18-44 40-44s40 17 40 44" fill="#64748b"/></svg>'

const CAPABILITIES = [
  'access.users.read', 'access.users.grant', 'access.users.assign_roles', 'access.users.disable',
  'access.users.reset_password', 'access.roles.read', 'access.roles.manage', 'access.audit.read',
  'hr.employees.read', 'hr.employees.manage', 'hr.employees.archive', 'hr.employees.access_status.read',
  'hr.departments.read', 'hr.departments.manage', 'documents.items.read', 'documents.items.manage',
  'pmo.projects.read', 'pmo.projects.create', 'pmo.projects.manage', 'pmo.settings.manage',
  'pmo.tasks.read', 'pmo.tasks.create', 'pmo.tasks.write', 'pmo.tasks.approve',
  'settings.branding.manage', 'settings.company.read', 'settings.company.manage', 'settings.company.vat.manage', 'ai.use', MAIL_TEMPLATES_MANAGE, PAYMENTS_MANAGE, PAYMENTS_LINKS_MANAGE, PAYMENTS_SETTINGS_MANAGE, PAYMENTS_ORDERS_READ, PAYMENTS_REFUND, INTEGRATIONS_READ, INTEGRATIONS_MANAGE,
  ...INBOX_CAPABILITIES,
  ...CUSTOMERS_CAPABILITIES,
  ...PRODUCTS_CAPABILITIES,
  ...SALES_CAPABILITIES,
  ...INVENTORY_CAPABILITIES,
]

// The HR area sub-features (`hr.<area>`) gate the recruitment, shifts, onboarding, offboarding, assets and warnings pages on top of their capabilities.
const HR_AREA_FEATURES = ['hr.assets', 'hr.expenses', 'hr.offboarding', 'hr.onboarding', 'hr.payroll', 'hr.recruitment', 'hr.shifts', 'hr.warnings', 'hr.insurance']

const ME = {
  id: 2, name: 'Admin', login: 'admin', email: 'admin@example.com', lang: 'ar_001', tz: 'Asia/Riyadh',
  role: 'admin',
  roles: [{ id: 1, key: 'admin', name: { ar: 'مدير', en: 'Admin' }, type: 'built_in', protected: true, source: 'assignment' }],
  capabilities: CAPABILITIES, home_capabilities: CAPABILITIES, access_policy_version: 1, can_change_approval_settings: true,
  company: { id: 1, name: 'LiwanOS' }, companies: [{ id: 1, name: 'LiwanOS' }], home_company_id: 1, is_root_company: true, read_only: false,
  modules: ['liwan_chat', 'liwan_hr', 'liwan_documents', 'liwan_pmo'],
  entitlements: {
    'pmo.enabled': true, 'pmo.baselines': true, 'pmo.evm': true, 'pmo.change_control': true, 'meetings.enabled': true, 'tasks.enabled': true, 'customers.enabled': true, 'products.enabled': true, 'sales.enabled': true, 'inventory.enabled': true, 'hr.enabled': true, 'finance.enabled': true, 'chat.enabled': true, 'ai.enabled': true, 'payments.enabled': true, 'integrations.enabled': true, 'integrations.sites': true,
    ...Object.fromEntries(INBOX_FEATURES.map(feature => [feature, true])),
    ...Object.fromEntries(HR_AREA_FEATURES.map(feature => [feature, true])),
    'users.limit': null, 'projects.max_projects': null, 'storage.limit_mb': null,
  },
  platform: {
    schema_version: 1, policy_revision: 1, is_demo: false, demo_expires_at: null, state: 'active', valid_until: null, read_only: false,
    readable_features: ['ai.enabled', 'chat.enabled', 'company_tax.enabled', 'crm.enabled', 'crm.export', 'crm.import', 'customers.enabled', 'finance.enabled', 'hr.enabled', ...HR_AREA_FEATURES, ...INBOX_FEATURES, 'integrations.enabled', 'integrations.sites', 'meetings.enabled', 'inventory.enabled', 'payments.enabled', 'pmo.baselines', 'pmo.change_control', 'pmo.enabled', 'pmo.evm', 'products.enabled', 'sales.enabled', 'tasks.enabled'],
    writable_features: ['ai.enabled', 'chat.enabled', 'company_tax.enabled', 'crm.enabled', 'crm.export', 'crm.import', 'customers.enabled', 'finance.enabled', 'hr.enabled', ...HR_AREA_FEATURES, ...INBOX_FEATURES, 'integrations.enabled', 'integrations.sites', 'meetings.enabled', 'inventory.enabled', 'payments.enabled', 'pmo.baselines', 'pmo.change_control', 'pmo.enabled', 'pmo.evm', 'products.enabled', 'sales.enabled', 'tasks.enabled'],
  },
  terminology: { ar: {}, en: {} },
}

const BRANDING = {
  name: 'ليوان',
  logo_url: 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"><rect width="32" height="32" rx="6" fill="#14102a"/></svg>'),
  primary_color: process.env.PREVIEW_PRIMARY_COLOR || '#14102a',
  font: 'IBM Plex Sans Arabic',
}

// The company profile (/api/v1/admin/company): PATCH merges the sent fields, so the pages can be exercised end to end.
const COMPANY_COUNTRY = { id: 192, name: 'المملكة العربية السعودية', code: 'SA' }
const COMPANY_STATES = { 192: [{ id: 1, name: 'الرياض', code: 'RUH' }, { id: 2, name: 'مكة المكرمة', code: 'MAK' }], 229: [{ id: 3, name: 'دبي', code: 'DU' }] }
const COMPANY = {
  id: 1, name: 'ليوان', logo_url: null, report_header: 'منصة عربية موحّدة لتشغيل الشركات', company_registry: '1010000000',
  vat_registered: true, vat_registration_editable: true, is_root_company: true, vat: '300000000000003',
  address: {
    street: 'طريق الملك فهد', street2: 'العليا', city: 'الرياض', zip: '12211', state: { id: 1, name: 'الرياض' },
    country: COMPANY_COUNTRY,
  },
  email: 'info@liwan.example', phone: '+966110000000', website: null,
  currency: { id: 5, name: 'SAR', symbol: 'ر.س' },
  // What an installed application adds to the profile (here: a text field and a select), flat by name on PATCH.
  extensions: [
    { name: 'building_code', section: 'address', kind: 'text', label: 'رقم المبنى', value: '1234' },
    { name: 'id_scheme', section: 'identity', kind: 'selection', label: 'نوع المعرّف الإضافي', value: 'CRN', options: [{ value: 'CRN', label: 'السجل التجاري' }, { value: 'MOM', label: 'رخصة البلدية' }] },
  ],
}
// The establishment's one tax choice (GET/PATCH /api/v1/admin/company/tax), kept beside the profile it shares its
// registration with: a saved registration change updates both, so the profile's VAT number field follows the card.
const COMPANY_TAX = { registered: true, price_mode: 'included' }
function companyTax() {
  return {
    registered: COMPANY_TAX.registered,
    price_mode: COMPANY_TAX.price_mode,
    choice: COMPANY_TAX.registered ? COMPANY_TAX.price_mode : 'none',
    locked: false,
    can_change: true,
    is_root_session: true,
  }
}

const COMPANY_ADDRESS_FIELDS = ['street', 'street2', 'city', 'zip']
const COMPANY_COMPLETENESS = [company => company.name, company => company.logo_url, company => company.address.country, ...['company_registry', 'vat', 'email', 'phone'].map(key => company => company[key]), ...['street', 'city', 'zip'].map(key => company => company.address[key])]

function companyProfile() {
  const done = COMPANY_COMPLETENESS.filter(filled => filled(COMPANY)).length
  return { ...COMPANY, completeness: { done, total: COMPANY_COMPLETENESS.length } }
}

function patchCompany(patch) {
  for (const [key, value] of Object.entries(patch)) {
    if (key === 'state_id') COMPANY.address.state = (COMPANY_STATES[COMPANY.address.country?.id] ?? []).find(state => state.id === value) ?? null
    else if (COMPANY_ADDRESS_FIELDS.includes(key)) COMPANY.address[key] = value
    else if (COMPANY.extensions.some(extension => extension.name === key)) COMPANY.extensions.find(extension => extension.name === key).value = value
    else COMPANY[key] = value
  }
  // The registration is one establishment fact: the profile and the tax card answer it alike.
  if (Object.hasOwn(patch, 'vat_registered')) COMPANY_TAX.registered = Boolean(patch.vat_registered)
}

const CHARTER = {
  code: 'P-1', state: 'approved', type: { id: 1, name: 'داخلي', charter_steps: [] }, owning_unit: { id: 1, name: 'مكتب المشاريع' },
  sponsor: { id: 2, name: 'Admin' }, authority: '', rationale: '', benefits: '',
  scope: '', exclusions: '', high_level_requirements: '', deliverables: [],
  budget_state: 'unknown', amount: null, currency: null, priority: 'normal',
  assumptions: '', constraints: '', closure: '',
  approval_required: false, can_review: false, submitted_by: null, submitted_at: null,
  approved_by: null, approved_at: null, return_note: '',
}

// Per-user appearance (PATCH /api/v1/me/appearance); /me carries it once saved.
const appearance = { mode: 'light', font_size: 'small' }

const STAGES = [
  { id: 11, name: 'جديد', sequence: 1, fold: false, task_count: 2 },
  { id: 12, name: 'جارٍ', sequence: 2, fold: false, task_count: 1 },
]

const PROJECTS = [
  {
    id: 1, name: 'مشروع ألفا', status: 'on_track', progress: 40, task_count: 3, closed_task_count: 1,
    active: true, can_manage: true, manager: { id: 2, name: 'Admin' }, date_end: '2035-12-31',
    allowed_actions: ['read', 'write', 'archive'], charter_state: 'approved',
  },
  {
    id: 2, name: 'مشروع بيتا', status: 'off_track', progress: 10, task_count: 1, closed_task_count: 0,
    active: true, can_manage: true, manager: { id: 2, name: 'Admin' }, date_end: '2035-06-30',
    allowed_actions: ['read', 'write', 'archive'], charter_state: 'approved',
  },
  {
    id: 3, name: 'مشروع جاما', status: 'at_risk', progress: 55, task_count: 2, closed_task_count: 0,
    active: true, can_manage: false, manager: { id: 2, name: 'Admin' }, date_end: '2035-03-01',
    allowed_actions: ['read'], charter_state: 'approved',
  },
]

const COPIES = []
// Rows the Liwan AI audit endpoint received; GET /__mock/ai-audit exposes them to specs.
const AI_AUDIT = []
// Provider usage rows (POST /api/v1/ai/usage/service); GET /__mock/ai-usage exposes them to specs.
const AI_USAGE = []
// The web gate for /ai checks this alias capability literally (apps/web/app/modules/ai/manifest.ts).
const AI_USE = 'ai.use'
const PMO_AGENT = {
  key: 'pmo', name: { ar: 'وكيل المشاريع', en: 'Projects agent' }, description: { ar: 'المشاريع ومهامها وميزانياتها', en: 'Projects, their tasks and budgets' },
  instructions: { ar: 'أنت وكيل المشاريع.', en: 'You are the projects agent.' }, pages: ['pmo', 'project'],
}
const AI_AGENT_SETTINGS = { pmo: { enabled: true, read_only: false, memory: true, role_ids: [], revision: 0, tools: { 'pmo.list_my_tasks': 'on', 'pmo.draft_project': 'on' } } }
const AI_AGENT_TOOLS = [
  { name: 'pmo.list_my_tasks', kind: 'read', description: { ar: 'يعرض مهامي', en: 'List my tasks' }, external: false },
  { name: 'pmo.draft_project', kind: 'draft', description: { ar: 'مسودة مشروع', en: 'Project draft' }, external: false },
]
function aiAgentSetting(key) {
  const state = AI_AGENT_SETTINGS[key]
  return {
    key, name: PMO_AGENT.name, description: PMO_AGENT.description, enabled: state.enabled, read_only: state.read_only, memory: state.memory, memory_fixed: false,
    role_ids: state.role_ids, revision: state.revision, tools: AI_AGENT_TOOLS.map(tool => ({ ...tool, mode: state.tools[tool.name] })),
  }
}
const AI_SETTINGS = {
  provider_mode: 'platform', messages_per_user_monthly: 0, monthly_spend_ceiling: 0, external_send: 'draft_only', knowledge_enabled: false, revision: 1,
  consent: {
    required_version: '2026-11-05-draft-2',
    text_ar: 'مسودة بانتظار المراجعة القانونية.\n\nإقرار استخدام الذكاء الاصطناعي وإخلاء المسؤولية.',
    text_en: 'Draft pending legal review.\n\nAI use acknowledgement and liability disclaimer.',
    text_hash: 'a'.repeat(64), signed: null,
  },
  usage: { month: '2026-11', messages_used: 0, messages_limit: 500, assist_used: 0, assist_limit: 300, output_tokens_per_run: 8000, input_tokens_per_run: 100000 },
}

// Charter approval fixtures. Their charters live in CHARTER_STATE (project id -> charter + write token) so the
// transition routes can mutate them; POST /api/v1/__mock/reset-charters restores the seeds between spec runs.
// They stay out of PROJECTS so list-based specs keep their three rows; only charter_review=1 lists them.
const MOCK_USER = { id: 2, name: 'Admin' }
const NOW = () => new Date().toISOString().slice(0, 19)
const PERSON_NAMES = { 2: 'Admin', 5: 'نورة الحربي', 6: 'سارة محمد' }
const REVIEW_BASE = {
  status: 'on_track', progress: 0, task_count: 0, closed_task_count: 0,
  active: true, can_manage: true, manager: { id: 5, name: 'نورة الحربي' }, date_end: '2035-12-31',
  allowed_actions: ['read', 'write', 'archive'],
}
const REVIEW_PROJECTS = [
  { ...REVIEW_BASE, id: 8001, name: 'ميثاق بانتظار الاعتماد' },
  { ...REVIEW_BASE, id: 8002, name: 'ميثاق أُعيد للتعديل' },
]
const CHARTER_STATE = new Map()
function seedReviewCharters() {
  CHARTER_STATE.clear()
  CHARTER_STATE.set(8001, {
    updated_at: 'v1',
    charter: {
      ...CHARTER, code: 'P-8001', state: 'submitted', approval_required: true, can_review: true,
      submitted_by: { id: 5, name: 'نورة الحربي' }, submitted_at: '2026-10-14T09:00:00',
    },
  })
  CHARTER_STATE.set(8002, {
    updated_at: 'v1',
    charter: {
      ...CHARTER, code: 'P-8002', state: 'draft', approval_required: true, can_review: false,
      return_note: 'أضف مؤشرات قياس واضحة للأهداف.',
    },
  })
}
seedReviewCharters()
const PROJECT_CORE = new Map()
const PROJECT_PREFERENCES = new Map([1, 2, 3, 8001, 8002].map(id => [id, { planning: true, governance: true, finance: true }]))
const TOOL_KEYS = ['planning', 'governance', 'finance']
function toolsOf(p) {
  return Object.fromEntries(TOOL_KEYS.map(key => {
    const policy = SETTINGS[`${key}_tool_policy`]
    return [key, { policy, enabled: policy === 'enabled' || policy === 'optional' && (PROJECT_PREFERENCES.get(p.id)?.[key] ?? false), can_toggle: policy === 'optional' && p.active && p.can_manage }]
  }))
}
const allProjects = () => [...PROJECTS, ...COPIES, ...REVIEW_PROJECTS]
const stateOf = p => { const state = CHARTER_STATE.get(p.id) ?? { charter: CHARTER, updated_at: 'v1' }; return {...state,charter:{...state.charter,approval_required:SETTINGS.require_charter_approval}} }
// Lifecycle phases (project id -> phase). The seeded workspace projects are already planning; review and
// created projects start at initiating like the server column default. The reset restores them.
const PHASES = ['initiating', 'planning', 'executing', 'closing', 'closed']
const PHASE_OF = new Map()
const phaseOf = p => PHASE_OF.get(p.id) ?? (PROJECTS.includes(p) ? 'planning' : 'initiating')
// The list's `status` (one status, a comma list of them, or `unset`) and `mine` filters; the mock user (id 2) manages every project.
function projectMatchesFilters(project, params) {
  const statuses = (params.get('status') ?? '').split(',').filter(Boolean)
  const byStatus = !statuses.length || (statuses[0] === 'unset' ? !project.status : statuses.includes(project.status))
  return byStatus && (!['1', 'true'].includes(params.get('mine') ?? '') || project.manager?.id === 2)
}

const listItem = p => ({ ...p, charter_state: toolsOf(p).governance.enabled ? stateOf(p).charter.state : null, phase: toolsOf(p).governance.enabled ? phaseOf(p) : null })

// Mirrors Project._liwan_phase_state: the gate into planning asks for the charter, the gate into executing for a baseline (warning).
function phaseState(p) {
  const index = PHASES.indexOf(phaseOf(p))
  const next = PHASES[index + 1] ?? null
  const nextChecks = next === 'planning' && SETTINGS.require_charter_approval ? [{ key: 'charter_approved', ok: stateOf(p).charter.state === 'approved' }] : next === 'executing' ? [baselineGateCheck(p.id)] : []
  return { current: PHASES[index], next, previous: PHASES[index - 1] ?? null, next_checks: nextChecks }
}

function projectDetail(p) {
  const tools = toolsOf(p)
  const core = PROJECT_CORE.get(p.id) ?? {}
  const charter = {...stateOf(p).charter}
  if (!tools.finance.enabled) Object.assign(charter,{budget_state:null,amount:null,currency:null})
  return {
    ...listItem(p),
    stages: STAGES,
    description_html: core.description ?? '<p>وصف</p>',
    objectives: core.objectives ?? [], success_criteria: core.success_criteria ?? '', tools,
    privacy_visibility: core.privacy_visibility ?? 'employees',
    date_start: core.date_start !== undefined ? core.date_start : (PROJECTS.includes(p) ? '2026-01-01' : null),
    date_end: p.date_end,
    tags: [],
    followers_count: 1,
    can_read_finance: true,
    milestone_count: tools.planning.enabled ? 0 : null,
    allow_task_dependencies: false,
    completion_approval: 'none',
    completion_approver: null,
    updated_at: stateOf(p).updated_at,
    charter: tools.governance.enabled ? charter : null,
    phase_state: tools.governance.enabled ? phaseState(p) : null,
    change_control_mode: SETTINGS.change_control_mode,
  }
}

function task(id, name, state, extra = {}) {
  return {
    id, name, description_excerpt: '', subtask_count: 0, subtask_done_count: 0, attachment_count: 0, project: { id: 1, name: 'مشروع ألفا' }, state, priority: '1',
    date_deadline: extra.date_deadline ?? '2035-01-15',
    days_remaining: extra.days_remaining ?? 120,
    is_overdue: Boolean(extra.is_overdue), is_closed: state === 'done' || state === 'cancelled',
    personal_stage: null, stage: { id: 11, name: 'جديد' },
    assignees: [{ id: 2, name: 'Admin' }], tags: [],
    can_write: true, can_approve: true,
    allowed_transitions: ['in_progress', 'changes_requested', 'approved', 'waiting', 'done', 'cancelled'],
  }
}

// Scroll restoration can only be exercised against a list taller than the
// viewport, so MOCK_TASK_COUNT pads the fixture on demand. It defaults to the
// original four so every existing spec keeps the counts it asserts.
const EXTRA_TASKS = Math.max(0, Number(process.env.MOCK_TASK_COUNT ?? 0) - 4)
const TASKS = [
  task(101, 'مهمة جارية', 'in_progress'),
  task(102, 'مهمة تحتاج تعديلاً', 'changes_requested'),
  task(103, 'مهمة ملغاة', 'cancelled'),
  task(104, 'مهمة مكتملة', 'done'),
  ...Array.from({ length: EXTRA_TASKS }, (_, index) => task(105 + index, `مهمة ${index + 5}`, 'in_progress')),
]

const NOTIFICATIONS = {
  items: [
    { id: 501, kind: 'comment', task_id: 101, task_name: 'مهمة جارية', body: 'تعليق', created_at: '2026-09-07T10:00:00', is_read: false },
    { id: 502, kind: 'assignment', task_id: 102, task_name: 'مهمة تحتاج تعديلاً', body: 'إسناد', created_at: '2026-09-07T09:00:00', is_read: false },
    { id: 503, kind: 'deadline', task_id: 103, task_name: 'مهمة ملغاة', body: 'موعد', created_at: '2026-09-06T08:00:00', is_read: true },
  ],
  total: 3,
  unread_count: 2,
}

const CURRENCY = { id: 1, name: 'SAR', symbol: 'ر.س', decimal_places: 2 }

// Use the winning people fixture's display refs, without changing ME's auth
// persona. Both providers receive the already-created canonical fixture data.
const peoplePath = '/api/v1/people'
const peopleUrl = new URL(`http://localhost${peoplePath}`)
const taskPeople = process.env.MODULE_UI_PREVIEW === '1'
  ? moduleUiPreviewData(peoplePath, peopleUrl)
  : process.env.PROJECTS_UI_PREVIEW === '1'
    ? projectsPreviewData(peoplePath, peopleUrl, { PROJECTS, TASKS, projectDetail, reportRow, CURRENCY })
    : undefined
if (Array.isArray(taskPeople)) {
  for (const item of TASKS) {
    item.assignees = item.assignees.map(assignee => ({
      ...assignee, name: taskPeople.find(person => person.id === assignee.id)?.name ?? assignee.name,
    }))
  }
}


function reportRow(p) {
  return {
    project: { id: p.id, name: p.name, status: p.status },
    finance: {
      project_id: p.id,
      currency: CURRENCY,
      charter_estimate: null,
      planned: 1000,
      actual: 300,
      remaining: 700,
      utilization_percent: 30,
      over_budget: false,
      budget_count: 1,
      expense_count: 1,
      actual_source: 'manual',
      actual_account: null,
      can_read_actual_lines: false,
      can_choose_actual_account: false,
    },
    task_count: p.task_count,
    closed_task_count: p.closed_task_count,
    overdue_task_count: 0,
    progress: p.progress,
  }
}

const SETTINGS = {
  project_creators: 'managers',
  planning_tool_policy:'optional', governance_tool_policy:'optional', finance_tool_policy:'optional',
  finance_readers: 'managers',
  default_stages: [{ name: 'جديد', fold: false }, { name: 'جارٍ', fold: false }],
  require_manager_on_create: false,
  require_end_date_on_create: false,
  default_completion_approval: 'none',
  deadline_reminders_enabled: false,
  deadline_reminders_days_before: 3,
  overdue_digest_enabled: false,
  require_charter_approval: false,
  close_with_open_tasks: 'block',
  register_status_transitions: 'sequence',
  change_control_mode: 'optional',
  baseline_gate: 'warning', evm_progress_method: 'binary',
  extensions: [],
}

// DEMO_DATA=1 shows realistic Arabic business content instead of the test fixtures' names; specs run without it.
const DEMO_NAMES = process.env.DEMO_DATA === '1' ? [
  ['"name":"Admin"', '"name":"عبدالله الشهري"'],
  ['اشترِ الورق', 'اعتماد طلب شراء أجهزة المكتب'],
  ['مهمة جارية', 'إعداد عرض السعر لشركة الراجحي'],
  ['مهمة تحتاج تعديلاً', 'مراجعة عقد التوريد مع المورد'],
  ['مهمة ملغاة', 'إلغاء حجز قاعة الاجتماعات'],
  ['مهمة مكتملة', 'إرسال تقرير المبيعات الأسبوعي'],
  ['مشروع ألفا', 'تطوير المتجر الإلكتروني'],
  ['مشروع بيتا', 'تجهيز فرع جدة الجديد'],
  ['مشروع جاما', 'تحديث نظام الموارد البشرية'],
] : []
function json(res, status, body, extra = {}) {
  let payload = JSON.stringify(body)
  for (const [from, to] of DEMO_NAMES) payload = payload.replaceAll(from, to)
  res.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': Buffer.byteLength(payload),
    ...extra,
  })
  res.end(payload)
}

function fail(res, status, code, message) {
  json(res, status, { code, message })
}

function hasSession(req) {
  const cookie = req.headers.cookie || ''
  return hasFixtureSession(req) || cookie.split(';').some(part => part.trim() === `session_id=${SESSION}`)
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = []
    req.on('data', c => chunks.push(c))
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')))
    req.on('error', reject)
  })
}

function match(pathname, pattern) {
  const a = pathname.split('/').filter(Boolean)
  const b = pattern.split('/').filter(Boolean)
  if (a.length !== b.length) return null
  const params = {}
  for (let i = 0; i < a.length; i++) {
    if (b[i].startsWith(':')) params[b[i].slice(1)] = a[i]
    else if (a[i] !== b[i]) return null
  }
  return params
}

async function handle(req, res) {
  const url = new URL(req.url || '/', `http://127.0.0.1:${PORT}`)
  const path = url.pathname.replace(/\/+$/, '') || '/'
  const method = req.method || 'GET'
  process.stderr.write(`${method} ${path}${url.search}\n`)

  if (method === 'POST' && path === '/web/session/authenticate') {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    const params = body.params || {}
    if (params.db !== 'liwan_ui_mock_only' || params.login !== 'admin' || params.password !== 'admin') {
      return json(res, 200, { jsonrpc: '2.0', id: body.id ?? null, error: { code: 100, message: 'Access Denied' } })
    }
    return json(res, 200, { jsonrpc: '2.0', id: body.id ?? null, result: { uid: 2, username: 'admin', is_admin: true } }, {
      'set-cookie': `session_id=${SESSION}; Path=/; HttpOnly; SameSite=Lax`,
    })
  }

  if (method === 'POST' && path === '/web/session/get_session_info') {
    return json(res, 200, { jsonrpc: '2.0', result: { uid: hasSession(req) ? 2 : false, websocket_worker_version: '19.0-2' } })
  }

  if (method === 'POST' && path === '/web/session/destroy') {
    return json(res, 200, { jsonrpc: '2.0', result: {} }, {
      'set-cookie': 'session_id=; Path=/; Max-Age=0',
    })
  }

  if (method === 'GET' && path === '/api/v1/branding') return json(res, 200, BRANDING)

  if (method === 'GET' && process.env.MODULE_UI_PREVIEW === '1' && /^\/web\/image\/hr\.employee\/(1|3)\/avatar_128$/.test(path)) {
    if (!hasSession(req)) return fail(res, 403, 'forbidden', 'not logged in')
    res.writeHead(200, { 'content-type': 'image/svg+xml; charset=utf-8', 'cache-control': 'no-store' })
    res.end(HR_FIXTURE_AVATAR)
    return
  }

  if (method === 'GET' && path === '/__mock/ai-audit') return json(res, 200, { items: AI_AUDIT })
  if (method === 'GET' && path === '/__mock/ai-usage') return json(res, 200, { items: AI_USAGE })

  if (!path.startsWith('/api/v1/')) return fail(res, 404, 'not_found', `unknown path ${method} ${path}`)

  // The payer's routes answer without a session: the access token in the request is the only credential.
  if (await handlePublicPayments(req, res, path, url, { json, readBody })) return
  // The vendor Helpdesk intake the feedback form calls answers by its key alone, never by session.
  if (await handleFeedbackIntake(req, res, path, { json, readBody })) return
  // The invited requester's routes answer without a session too: the booking's access token is the only credential.
  if (await handlePublicAppointments(req, res, path, url, { json, readBody })) return
  // The customer's quotation link answers without a session too: the quotation's access token is the only credential.
  if (await handlePublicSales(req, res, path, url, { json, readBody })) return

  // Service-authorized like the real route: the bearer is the only credential, never a session.
  if (method === 'POST' && path === '/api/v1/ai/usage/service') {
    // The recorder credential is a 64-hex bearer derived per database; the mock checks its shape, not its value.
    if (!/^Bearer [0-9a-f]{64}$/.test(req.headers.authorization ?? '')) return json(res, 401, { code: 'unauthorized', message: 'bearer required' })
    let batch = {}
    try { batch = JSON.parse(await readBody(req) || '{}') } catch { batch = {} }
    if (!Array.isArray(batch.items)) return json(res, 422, { code: 'invalid', message: 'items are required', field: 'items' })
    // No items is the web gate's probe of the recorder.
    if (!batch.items.length) return json(res, 200, { items: [], total: 0 })
    if (!Number.isInteger(batch.user_id) || batch.user_id < 1) return json(res, 422, { code: 'invalid', message: 'user_id is required', field: 'user_id' })
    if (!Number.isInteger(batch.user_company_id) || batch.user_company_id < 1) return json(res, 422, { code: 'invalid', message: 'user_company_id is required', field: 'user_company_id' })
    // Like Odoo, a row is taken only against the turn it names: a start row of the same conversation and billing. The row
    // records the call itself; the turn is not part of it.
    const START_KINDS = ['message', 'setup', 'help']
    const unproven = batch.items.findIndex(item => {
      const turn = AI_AUDIT[item.turn_id - 1]
      return !turn || !START_KINDS.includes(turn.kind) || turn.conversation_id !== item.conversation_id || turn.expected_billing !== item.billing
    })
    if (unproven !== -1) return json(res, 422, { code: 'not_found', message: 'this call belongs to no turn its user started', field: `items.${unproven}.turn_id` })
    const rows = batch.items.map(({ turn_id: _turn, ...item }, index) => ({ ...item, id: AI_USAGE.length + index + 1 }))
    AI_USAGE.push(...rows)
    return json(res, 200, { items: rows, total: rows.length })
  }
  if (!hasSession(req)) return fail(res, 403, 'forbidden', 'not logged in')

  if (await handleSsrFixtures(req, res, path, url, { json, readBody, session: SESSION })) return
  if (method === 'GET' && EXPORT_PATHS.has(path) && /(?:^|;\s*)mock_export=too_large(?:;|$)/.test(req.headers.cookie ?? '')) return json(res, 422, EXPORT_TOO_LARGE)
  if (await handlePayments(req, res, path, { json, readBody })) return
  if (await handleMessageTemplates(req, res, path, url, { json, readBody })) return
  if (await handleHealthcare(req, res, path, { json, readBody })) return
  if (await handleIntegrations(req, res, path, { json, readBody })) return
  if (await handleCustomers(req, res, path, url, { json, readBody })) return
  if (await handleProducts(req, res, path, url, { json, readBody })) return
  if (await handleSales(req, res, path, url, { json, readBody })) return
  if (await handleInventory(req, res, path, url, { json, readBody })) return
  if (process.env.PROJECTS_UI_PREVIEW === '1' && await handleChanges(req, res, path, url, { json, readBody })) return
  if (process.env.PROJECTS_UI_PREVIEW === '1' && await handleBaselines(req, res, path, url, { json, readBody })) return
  if (process.env.PROJECTS_UI_PREVIEW === '1' && await handleEvm(req, res, path, url, { json, readBody })) return
  // Customer Inbox: conversations, settings and channels (inbox-ui-preview-data.mjs). The state lives for the process;
  // POST /api/v1/__mock/reset-inbox restores the seed so a spec starts from a known inbox.
  if (method === 'POST' && path === '/api/v1/__mock/reset-inbox') {
    resetInboxPreview()
    return json(res, 200, { ok: true })
  }
  if (/^\/api\/v1\/(inbox\/|settings\/inbox(\/|$))/.test(path)) {
    let body = {}
    if (method !== 'GET') {
      try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    }
    const answer = inboxPreviewData(method, path, url, body)
    if (answer?.file) {
      res.writeHead(200, { 'content-type': answer.file.mime ?? 'text/csv; charset=utf-8', 'content-disposition': `attachment; filename="${answer.file.filename}"`, 'cache-control': 'no-store' })
      return res.end(answer.file.body)
    }
    if (answer?.status === 204) { res.writeHead(204); return res.end() }
    if (answer) return json(res, answer.status, answer.body)
  }

  // Meetings: the minutes download is an attachment and the series accepts a quick extra occurrence (series 1 / meeting 1 only).
  if (method === 'GET' && match(path, '/api/v1/meetings/:id/minutes.pdf')) {
    res.writeHead(200, { 'content-type': 'application/pdf', 'content-disposition': 'attachment; filename="MTG-001.pdf"', 'cache-control': 'no-store' })
    res.end('%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n')
    return
  }
  if (method === 'POST' && match(path, '/api/v1/meeting-series/:id/occurrences')) {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    const seed = moduleUiPreviewData('/api/v1/meetings/1', url)
    if (!seed || match(path, '/api/v1/meeting-series/:id/occurrences').id !== '1') return fail(res, 404, 'not_found', 'series not found')
    const wrote = body.start_datetime && body.end_datetime
    return json(res, 201, {
      ...seed,
      id: 2,
      reference: 'MTG-002',
      state: 'draft',
      name: body.name || seed.name,
      ...(wrote ? { start_datetime: body.start_datetime, end_datetime: body.end_datetime, meeting_date: body.start_datetime.slice(0, 10) } : {}),
    })
  }
  if (method === 'GET' && path === '/api/v1/ai/tools') {
    // A reader (cookie mock_caps=reader) may not create projects, so Odoo would not offer it the draft tool.
    const reader = /(?:^|;\s*)mock_caps=reader(?:;|$)/.test(req.headers.cookie ?? '')
    const canCreate = !reader && capabilitiesForRequest(req.headers.cookie, moduleUiCapabilities).includes('pmo.projects.create')
    const items = [
      { name: 'pmo.list_my_tasks', kind: 'read', description: { ar: 'يعرض مهامي', en: 'List my tasks' }, input_schema: { type: 'object', properties: { limit: { type: 'integer' } } }, route: { method: 'GET', path: '/api/v1/tasks' }, input_map: { query: { filter: 'mine', limit: '$limit' } }, result_summary: ['items[].id', 'items[].name', 'items[].state', 'total'], draft_target: null, draft_model: null, requires_approval: AI_AGENT_SETTINGS.pmo.tools['pmo.list_my_tasks'] === 'approval', platform: false },
      ...(canCreate ? [{ name: 'pmo.draft_project', kind: 'draft', description: { ar: 'مسودة مشروع', en: 'Project draft' }, input_schema: { type: 'object', properties: { name: { type: 'string' } }, required: ['name'] }, route: null, input_map: {}, result_summary: [], draft_target: '/projects/new', draft_model: 'project.project', requires_approval: true, platform: false }] : []),
    ]
    return json(res, 200, { items, total: items.length, agents: [{ ...PMO_AGENT, memory: AI_AGENT_SETTINGS.pmo.memory }], limits: { tool_calls_per_run: 8, messages_monthly: 500, messages_used: AI_AUDIT.filter(a => a.kind === 'message').length, assist_monthly: null, assist_used: 0, policy: { provider_mode: 'platform', consent_signed: true, read_only: null, output_tokens_per_run: null, input_tokens_per_run: null, balance_granted: null, balance_left: null, allowance: null, allowance_left: null, allowance_resets_at: null, blocked: null, blocked_resets_at: null, spend_ceiling: null, spend_this_month: null } }, blocked_fields: [] })
  }
  // The sentence Odoo builds for a draft from the caller's own input (never the model's text); a read has no preview.
  if (method === 'POST' && path === '/api/v1/ai/tools/preview') {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    if (body.tool !== 'pmo.draft_project') return json(res, 404, { code: 'not_found', message: 'no such tool' })
    const name = body.input?.name
    return json(res, 200, { summary: { ar: `مسودة مشروع باسم «${name}»، وفيها: معايير النجاح، هدف واحد`, en: `Project draft named "${name}", with: success criteria, 1 objective` } })
  }
  // The AI settings of the tenant (ai.settings.manage): provider mode, the AI acknowledgement and this month's use.
  if (path === '/api/v1/ai/settings' || path === '/api/v1/ai/consent' || path === '/api/v1/ai/consent/revoke') {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    if (method === 'PATCH' && path === '/api/v1/ai/settings') {
      if (body.revision !== AI_SETTINGS.revision) return json(res, 409, { code: 'conflict', message: 'the AI settings changed since they were read' })
      const { revision: _read, ...changes } = body
      Object.assign(AI_SETTINGS, { ...changes, revision: AI_SETTINGS.revision + 1 })
    } else if (method === 'POST' && path === '/api/v1/ai/consent') {
      if (body.text_hash !== AI_SETTINGS.consent.text_hash) return json(res, 422, { code: 'invalid', message: 'stale text', field: 'text_hash' })
      AI_SETTINGS.consent.signed = { user: { id: 2, name: 'مدير النظام' }, signed_at: new Date().toISOString(), text_version: AI_SETTINGS.consent.required_version }
    } else if (method === 'POST' && path === '/api/v1/ai/consent/revoke') {
      AI_SETTINGS.consent.signed = null
    } else if (method !== 'GET') return json(res, 405, { code: 'invalid', message: 'method' })
    return json(res, 200, { ...AI_SETTINGS, usage: { ...AI_SETTINGS.usage, messages_used: AI_AUDIT.filter(a => a.kind === 'message').length } })
  }
  if (method === 'POST' && path === '/api/v1/ai/knowledge/rebuild') return json(res, 200, { queued: true })
  if (method === 'GET' && path === '/api/v1/ai/monitoring') {
    return json(res, 200, {
      month: AI_SETTINGS.usage.month, totals: { messages: 41, input_tokens: 182000, output_tokens: 61000, tool_calls: 27 },
      users: { items: [{ user: { id: 2, name: 'مدير النظام' }, messages: 26, tokens: 160000, tool_calls: 18 }, { user: { id: 5, name: 'هدى العتيبي' }, messages: 15, tokens: 83000, tool_calls: 9 }], total: 2 },
      tools: { items: [{ tool_name: 'pmo.list_my_tasks', calls: 19 }, { tool_name: 'pmo.draft_project', calls: 8 }], total: 2 },
      agents: { items: [{ agent: 'pmo', calls: 21 }, { agent: 'core', calls: 6 }], total: 2 },
    })
  }
  // The company whose notes a settings manager reviews: the current one.
  if ((method === 'GET' || method === 'POST') && path === '/api/v1/ai/company-memory/authorize') return json(res, 200, { company_id: 1 })
  // The agents of the enabled applications and how the administrator narrowed them (ai.settings.manage).
  if (path === '/api/v1/ai/agents' || path.startsWith('/api/v1/ai/agents/')) {
    if (method === 'PATCH') {
      const key = decodeURIComponent(path.slice('/api/v1/ai/agents/'.length))
      if (!AI_AGENT_SETTINGS[key]) return json(res, 404, { code: 'not_found', message: 'no such agent' })
      let body = {}
      try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
      const { tools, revision, ...rest } = body
      if (revision !== AI_AGENT_SETTINGS[key].revision) return json(res, 409, { code: 'conflict', message: 'the agent settings changed since they were read' })
      Object.assign(AI_AGENT_SETTINGS[key], rest, { revision: revision + 1 })
      Object.assign(AI_AGENT_SETTINGS[key].tools, tools ?? {})
    } else if (method !== 'GET' || path !== '/api/v1/ai/agents') return json(res, 405, { code: 'invalid', message: 'method' })
    return json(res, 200, { items: [aiAgentSetting('pmo')], total: 1 })
  }
  // The mode a conversation started in, from its first audit row (setup and help rows name theirs; a message row is an ordinary one).
  const modeMatch = method === 'GET' && path.match(/^\/api\/v1\/ai\/conversations\/([^/]+)\/mode$/)
  if (modeMatch) {
    const first = AI_AUDIT.find(row => row.conversation_id === decodeURIComponent(modeMatch[1]))
    return json(res, 200, { mode: first ? (first.kind === 'message' ? 'assistant' : first.kind) : null })
  }
  if (method === 'POST' && path === '/api/v1/ai/audit') {
    let entry = {}
    try { entry = JSON.parse(await readBody(req) || '{}') } catch { entry = {} }
    // Odoo stamps the acknowledgement itself from the row's result (issue #556); the wire never carries it.
    AI_AUDIT.push(entry.result === 'approved' ? { ...entry, attested_at: NOW() } : entry)
    return json(res, 200, { id: AI_AUDIT.length, messages_used: AI_AUDIT.filter(a => a.kind === 'message').length, messages_limit: 500 })
  }


  if (process.env.MODULE_UI_PREVIEW === '1' && method !== 'GET' && /^\/api\/v1\/(hr\/(payroll\/|branch-strictness$)|__mock\/reset-payroll$)/.test(path)) {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    const write = hrPayrollPreviewWrite(method, path, body)
    if (write?.status === 204) { res.writeHead(204); return res.end() }
    if (write?.file) {
      res.writeHead(200, { 'content-type': 'text/csv; charset=utf-8', 'content-disposition': `attachment; filename="${write.file.filename}"` })
      return res.end(write.file.body)
    }
    if (write) return json(res, write.status, write.body)
  }

  if (process.env.MODULE_UI_PREVIEW === '1' && method !== 'GET' && /^\/api\/v1\/(hr\/warning|__mock\/reset-warnings$)/.test(path)) {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    const write = hrWarningsPreviewWrite(method, path, body)
    if (write) return json(res, write.status, write.body)
  }

  if (process.env.MODULE_UI_PREVIEW === '1' && method !== 'GET' && path.startsWith('/api/v1/hr/shifts/requests/')) {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    const write = hrShiftRequestsPreviewWrite(method, path, body)
    if (write) return json(res, write.status, write.body)
  }

  if (process.env.MODULE_UI_PREVIEW === '1' && method !== 'GET' && path === '/api/v1/hr/shifts/roster/week') {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    const write = hrShiftRosterPreviewWrite(method, path, body)
    if (write) return json(res, write.status, write.body)
  }

  if (process.env.MODULE_UI_PREVIEW === '1' && method !== 'GET' && /^\/api\/v1\/(hr\/insurance|__mock\/reset-insurance$)/.test(path)) {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    const write = hrInsurancePreviewWrite(method, path, body)
    if (write) return json(res, write.status, write.body)
  }

  if (process.env.MODULE_UI_PREVIEW === '1' && method !== 'GET' && /^\/api\/v1\/(crm\/|__mock\/(reset-crm|crm-win-by-order)$)/.test(path)) {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    const write = crmPreviewWrite(method, path, body)
    if (write) return json(res, write.status, write.body)
  }

  // Finance: internal transfer, partner bank accounts and the fiscal transfer account (finance-documents-ui-preview-data.mjs).
  if (process.env.MODULE_UI_PREVIEW === '1' && /^\/api\/v1\/finance\/(setup(\/fiscal)?|accounts|payments\/transfer|partners\/\d+\/bank-accounts)/.test(path)) {
    let body = {}
    if (method !== 'GET') {
      try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    }
    const answer = financeGapsPreview(method, path, url, body)
    if (answer) return json(res, answer.status, answer.body)
  }

  if (process.env.MODULE_UI_PREVIEW === '1' && method === 'GET') {
    if (path === '/api/v1/me') {
      // mock_readonly=payroll leaves hr.payroll readable but not writable, like an expired tenant;
      // mock_readonly=no-policy drops the whole platform policy (the fail-closed case).
      const cookie = req.headers.cookie ?? ''
      const readOnlyPayroll = /(?:^|;\s*)mock_readonly=payroll(?:;|$)/.test(cookie)
      const noPolicy = /(?:^|;\s*)mock_readonly=no-policy(?:;|$)/.test(cookie)
      // mock_features=no_crm_import removes the package sub-feature crm.import from both lists, like a plan without imports.
      const noCrmImport = /(?:^|;\s*)mock_features=no_crm_import(?:;|$)/.test(cookie)
      const base = { ...ME }
      if (noPolicy) delete base.platform
      const platform = readOnlyPayroll ? { ...ME.platform, writable_features: ME.platform.writable_features.filter(key => key !== 'hr.payroll') } : ME.platform
      // `mock_feature_off=<key>` closes named sub-features for this request, like a tenant that did not buy them;
      // the gate spec turns `crm.import` off to test a plan without the import sub-feature.
      const off = featuresOffForRequest(req.headers.cookie)
      const without = keys => keys.filter(key => !off.includes(key))
      const closedPlatform = platform && off.length
        ? { ...platform, readable_features: without(platform.readable_features), writable_features: without(platform.writable_features) }
        : platform
      // An opt-in `mock_caps` grant also switches on its applications, for that request only.
      const grant = optInGrantForRequest(cookie)
      const grantFeatures = grant ? Object.fromEntries(grant.features.map(feature => [feature, true])) : {}
      const grantPlatform = closedPlatform && grant
        ? {
            ...closedPlatform,
            readable_features: [...new Set([...closedPlatform.readable_features, ...Object.keys(grantFeatures)])],
            writable_features: [...new Set([...closedPlatform.writable_features, ...Object.keys(grantFeatures)])],
          }
        : closedPlatform
      const withGrant = { ...base, entitlements: { ...base.entitlements, ...grantFeatures }, modules: grant ? [...base.modules, ...grant.modules] : base.modules }
      return json(res, 200, { ...withGrant, ...branchSessionOverrides(cookie), ...(noPolicy ? {} : { platform: grantPlatform }), appearance, capabilities: [...capabilitiesForRequest(req.headers.cookie, [...moduleUiCapabilities, MAIL_TEMPLATES_MANAGE, PAYMENTS_MANAGE, PAYMENTS_LINKS_MANAGE, PAYMENTS_SETTINGS_MANAGE, PAYMENTS_ORDERS_READ, PAYMENTS_REFUND, INTEGRATIONS_READ, INTEGRATIONS_MANAGE, ...INBOX_CAPABILITIES, ...CUSTOMERS_CAPABILITIES, ...PRODUCTS_CAPABILITIES, ...SALES_CAPABILITIES, ...INVENTORY_CAPABILITIES]), AI_USE, 'ai.settings.manage'] })
    }
    const preview = moduleUiPreviewData(path, url)
    if (preview?.refusal) return json(res, preview.refusal.status, preview.refusal.body)
    if (preview?.file) {
      res.writeHead(200, { 'content-type': 'text/csv; charset=utf-8', 'content-disposition': `attachment; filename="${preview.file.filename}"` })
      return res.end(preview.file.body)
    }
    if (preview !== undefined) return json(res, 200, preview)
  }

  if (process.env.PROJECTS_UI_PREVIEW === '1' && method === 'GET') {
    const taskRead = path.match(/^\/api\/v1\/tasks\/(\d+)\/(attachments|dependencies\/candidates)$/)
    if (taskRead) {
      const item = TASKS.find(task => task.id === Number(taskRead[1]))
      if (!item) return fail(res, 404, 'not_found', 'task not found')
      if (taskRead[2] === 'attachments') {
        const detail = projectsPreviewData(`/api/v1/tasks/${item.id}`, url, { PROJECTS, TASKS, projectDetail, reportRow, CURRENCY })
        return json(res, 200, { items: detail.attachments, total: detail.attachments.length })
      }
      const requested = Number(url.searchParams.get('limit') ?? 50)
      const offset = Number(url.searchParams.get('offset') ?? 0)
      if (!Number.isInteger(requested) || requested < 0 || !Number.isInteger(offset) || offset < 0) return fail(res, 422, 'invalid', 'limit and offset must be nonnegative integers')
      const limit = Math.min(requested || 50, 200) // limit=0 means the route default, as in the real route
      const q = (url.searchParams.get('q') ?? '').trim().toLowerCase()
      const project = PROJECTS.find(project => project.id === item.project?.id)
      const candidates = (project?.active ? TASKS : [])
        .filter(task => task.id !== item.id && task.project?.id === item.project?.id && (!q || task.name.toLowerCase().includes(q)))
        .sort((a, b) => a.name.localeCompare(b.name, 'ar') || a.id - b.id)
        .map(({ id, name, state }) => ({ id, name, state }))
      return json(res, 200, { items: candidates.slice(offset, offset + limit), total: candidates.length })
    }
    const preview = pmoPreviewData(path, url, { PROJECTS, TASKS, CURRENCY })
      ?? projectsPreviewData(path, url, { PROJECTS, TASKS, projectDetail, reportRow, CURRENCY })
    if (preview !== undefined) return json(res, 200, path === '/api/v1/people' ? preview.map(person => ({ ...person, user_id: person.user_id ?? person.id })) : preview)
  }
  if (method === 'GET' && path === '/api/v1/me') return json(res, 200, { ...ME, appearance })
  if (method === 'PATCH' && path === '/api/v1/me/appearance') {
    let patch = {}
    try { patch = JSON.parse(await readBody(req) || '{}') } catch { patch = {} }
    Object.assign(appearance, patch)
    return json(res, 200, { ...ME, appearance })
  }
  if (method === 'GET' && path === '/api/v1/admin/branding') return json(res, 200, BRANDING)
  if (method === 'PATCH' && path === '/api/v1/admin/branding') {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    if (typeof body.primary_color === 'string' && /^#[0-9a-fA-F]{6}$/.test(body.primary_color)) BRANDING.primary_color = body.primary_color
    return json(res, 200, BRANDING)
  }
  if (method === 'GET' && path === '/api/v1/admin/company') return json(res, 200, companyProfile())
  if (method === 'PATCH' && path === '/api/v1/admin/company') {
    let patch = {}
    try { patch = JSON.parse(await readBody(req) || '{}') } catch { patch = {} }
    if (Object.hasOwn(patch, 'name') && !String(patch.name ?? '').trim()) return json(res, 422, { code: 'invalid', message: 'name must not be empty', field: 'name' })
    if (Object.hasOwn(patch, 'country_id')) return json(res, 422, { code: 'invalid', message: "field 'country_id' is not writable", field: 'country_id' })
    patchCompany(patch)
    return json(res, 200, companyProfile())
  }
  if (method === 'POST' && path === '/api/v1/admin/company/logo') {
    COMPANY.logo_url = BRANDING.logo_url
    return json(res, 200, companyProfile())
  }
  if (method === 'GET' && path === '/api/v1/admin/company/tax') return json(res, 200, companyTax())
  if (method === 'PATCH' && path === '/api/v1/admin/company/tax') {
    let patch = {}
    try { patch = JSON.parse(await readBody(req) || '{}') } catch { patch = {} }
    const unknown = Object.keys(patch).find(key => !['registered', 'price_mode'].includes(key))
    if (unknown) return json(res, 422, { code: 'invalid', message: 'field is not accepted', field: unknown })
    if (!Object.keys(patch).length) return json(res, 422, { code: 'invalid', message: 'no fields to update' })
    if (Object.hasOwn(patch, 'registered') && typeof patch.registered !== 'boolean') return json(res, 422, { code: 'invalid', message: 'registered must be a boolean', field: 'registered' })
    if (Object.hasOwn(patch, 'price_mode') && !['included', 'added'].includes(patch.price_mode)) return json(res, 422, { code: 'invalid', message: 'price_mode must be included or added', field: 'price_mode' })
    if (Object.hasOwn(patch, 'price_mode')) COMPANY_TAX.price_mode = patch.price_mode
    if (Object.hasOwn(patch, 'registered') && patch.registered !== COMPANY_TAX.registered) {
      COMPANY_TAX.registered = patch.registered
      // The registration lives on the same establishment fact the profile reports.
      COMPANY.vat_registered = patch.registered
    }
    return json(res, 200, companyTax())
  }
  const states = match(path, '/api/v1/admin/company/countries/:id/states')
  if (method === 'GET' && states) return json(res, 200, { items: COMPANY_STATES[states.id] ?? [], total: (COMPANY_STATES[states.id] ?? []).length })
  if (method === 'GET' && path === '/api/v1/notifications') return json(res, 200, NOTIFICATIONS)
  if (method === 'POST' && match(path, '/api/v1/notifications/:id/read')) return json(res, 200, { updated: 1 })
  if (method === 'POST' && path === '/api/v1/notifications/read-all') return json(res, 200, { updated: 2 })
  const taskTransition = path.match(/^\/api\/v1\/tasks\/(\d+)\/transition$/)
  if (method === 'POST' && taskTransition) {
    const item = TASKS.find(task => task.id === Number(taskTransition[1]))
    if (!item) return fail(res, 404, 'not_found', 'task not found')
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    item.state = body.state
    item.is_closed = body.state === 'done' || body.state === 'cancelled'
    return json(res, 200, projectsPreviewData(`/api/v1/tasks/${item.id}`, url, { PROJECTS, TASKS, projectDetail, reportRow, CURRENCY }))
  }
  // «مهامي»: the home indicators and focus need the tasks application (its capability and feature are granted above).
  if (method === 'GET' && (path === '/api/v1/my-tasks' || path === '/api/v1/my-tasks/summary')) {
    const day = 24 * 60 * 60 * 1000
    // The wire format is UTC at second precision (UtcDateTimeSchema).
    const utc = offset => new Date(Date.now() + offset).toISOString().replace(/\.\d{3}Z$/, 'Z')
    const me = { id: 2, name: 'Admin', user_id: 2 }
    const personal = (id, name, offset) => ({ id, name, state: 'open', priority: 'normal', date_deadline: utc(offset), assignees: [me], source: 'personal', project: null, href: `/my-tasks/${id}` })
    const projectTask = TASKS.find(task => task.id === 101)
    const all = [
      personal(901, 'اشترِ الورق', -day), personal(902, 'راجع عرض السعر', 0),
      ...(projectTask ? [{ id: projectTask.id, name: projectTask.name, state: 'open', priority: 'normal', date_deadline: null, assignees: [me], source: 'project', project: { id: projectTask.project.id, name: projectTask.project.name }, href: `/projects/${projectTask.project.id}/tasks/${projectTask.id}` }] : []),
    ]
    const q = (url.searchParams.get('q') ?? '').trim().toLowerCase()
    const items = all.filter(task => (!q || task.name.toLowerCase().includes(q)) && (url.searchParams.get('scope') !== 'created' || task.source === 'personal'))
    if (path.endsWith('/summary')) return json(res, 200, { total: items.length, open: items.length, overdue: items.filter(task => task.date_deadline && Date.parse(task.date_deadline) < Date.now()).length, done: 0 })
    return json(res, 200, { items, total: items.length })
  }
  if (method === 'GET' && path === '/api/v1/tasks') {
    const q = (url.searchParams.get('q') ?? '').trim().toLowerCase()
    const items = q ? TASKS.filter(task => task.name.toLowerCase().includes(q)) : TASKS
    return json(res, 200, { items, total: items.length })
  }
  if (method === 'GET' && path === '/api/v1/tasks/summary') {
    const done = TASKS.filter(task => task.is_closed).length
    return json(res, 200, { total: TASKS.length, open: TASKS.length - done, overdue: TASKS.filter(task => !task.is_closed && task.is_overdue).length, done })
  }
  if (method === 'GET' && path === '/api/v1/projects') {
    if (url.searchParams.get('minimal') === '1') {
      const q = (url.searchParams.get('q') ?? '').trim()
      const limit = Math.min(Number(url.searchParams.get('limit') ?? 200) || 200, 200)
      const offset = Number(url.searchParams.get('offset') ?? 0)
      const items = PROJECTS
        .filter(p => projectMatchesFilters(p, url.searchParams) && searchFolded(p.name, q))
        .sort((a, b) => a.name.localeCompare(b.name) || a.id - b.id)
        .slice(offset, offset + limit)
        .map(p => ({ id: p.id, name: p.name }))
      return json(res, 200, items)
    }
    // charter_review=1 is the sponsor's "waiting for me" list: charters submitted and reviewable by the caller.
    const items = url.searchParams.get('charter_review') === '1'
      ? allProjects().filter(p => stateOf(p).charter.state === 'submitted' && stateOf(p).charter.can_review).map(listItem)
      : PROJECTS.filter(p => projectMatchesFilters(p, url.searchParams)).map(listItem)
    return json(res, 200, { items, total: items.length, can_create: true, can_list_archived: true })
  }
  if (method === 'POST' && path === '/api/v1/projects') {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    const name = typeof body.name === 'string' ? body.name.trim() : ''
    if (!name) return json(res, 422, { code: 'invalid', message: 'name is required', field: 'name' })
    const sponsorId = body.charter?.sponsor_id ?? null
    const id = 9000 + COPIES.length
    const created = { ...REVIEW_BASE, id, name, status: null, manager: { id: body.user_id ?? 2, name: PERSON_NAMES[body.user_id ?? 2] ?? 'Admin' } }
    created.date_end = body.date_end ?? body.date ?? null
    PROJECT_CORE.set(id,{description:body.description ?? '',objectives:(body.objectives ?? []).map((row,index)=>({id:index+1,goal:row.goal,metric:row.metric ?? '',target:row.target ?? ''})),success_criteria:body.success_criteria ?? '',date_start:body.date_start ?? null})
    PROJECT_PREFERENCES.set(id,{planning:false,governance:false,finance:false})
    COPIES.push(created)
    CHARTER_STATE.set(id, {
      updated_at: 'v1',
      charter: {
        ...CHARTER, code: `P-${id}`, state: 'draft', approval_required: SETTINGS.require_charter_approval,
        sponsor: sponsorId ? { id: sponsorId, name: PERSON_NAMES[sponsorId] ?? 'Admin' } : null,
      },
    })
    return json(res, 201, projectDetail(created))
  }
  // Charter transitions mirror the server: the write token must match, and each action has a required state.
  const transition = match(path, '/api/v1/projects/:id/charter/:action')
  if (method === 'POST' && transition && ['submit', 'approve', 'return', 'withdraw'].includes(transition.action)) {
    const p = allProjects().find(item => String(item.id) === transition.id)
    if (!p) return fail(res, 404, 'not_found', 'project not found')
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    const entry = stateOf(p)
    if (body.expected_updated_at !== entry.updated_at) return fail(res, 409, 'stale_write', 'the project changed since it was loaded')
    if (!toolsOf(p).governance.enabled) return fail(res,403,'forbidden','governance is unavailable')
    const charter = { ...entry.charter }
    const wrongState = () => fail(res, 409, 'charter_state', 'the charter is not in a state that allows this action')
    switch (transition.action) {
      case 'submit': {
        if (charter.state !== 'draft') return wrongState()
        const selfApproved = !charter.approval_required || charter.sponsor?.id === MOCK_USER.id
        charter.state = selfApproved ? 'approved' : 'submitted'
        if (selfApproved) Object.assign(charter, { approved_by: MOCK_USER, approved_at: NOW() })
        else Object.assign(charter, { submitted_by: MOCK_USER, submitted_at: NOW(), return_note: '' })
        break
      }
      case 'approve':
        if (charter.state !== 'submitted' || !charter.can_review) return wrongState()
        Object.assign(charter, { state: 'approved', can_review: false, approved_by: MOCK_USER, approved_at: NOW() })
        break
      case 'return': {
        if (charter.state !== 'submitted' || !charter.can_review) return wrongState()
        const note = typeof body.note === 'string' ? body.note.trim() : ''
        if (!note) return json(res, 422, { code: 'invalid', message: 'a return note is required', field: 'note' })
        Object.assign(charter, { state: 'draft', can_review: false, submitted_by: null, submitted_at: null, return_note: note })
        break
      }
      default:
        if (charter.state !== 'submitted') return wrongState()
        Object.assign(charter, { state: 'draft', can_review: false, submitted_by: null, submitted_at: null })
    }
    CHARTER_STATE.set(p.id, { charter, updated_at: `v${Number(entry.updated_at.slice(1)) + 1}` })
    return json(res, 200, projectDetail(p))
  }
  // Phase moves mirror the server's order: the body (phase, then write token), the project (404), the manager
  // check (403) before the token comparison (409), then one step at a time and every check for a forward move.
  const phaseMove = match(path, '/api/v1/projects/:id/phase')
  if (method === 'POST' && phaseMove) {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    if (!PHASES.includes(body.phase)) return json(res, 422, { code: 'invalid', message: 'unknown phase', field: 'phase' })
    if (!/^v\d+$/.test(body.expected_updated_at ?? '')) return json(res, 422, { code: 'invalid', message: 'expected_updated_at is required', field: 'expected_updated_at' })
    const p = allProjects().find(item => String(item.id) === phaseMove.id)
    if (!p) return fail(res, 404, 'not_found', 'project not found')
    if (!p.can_manage) return fail(res, 403, 'forbidden', 'not allowed')
    const entry = stateOf(p)
    if (body.expected_updated_at !== entry.updated_at) return fail(res, 409, 'stale_write', 'the project changed since it was loaded')
    const state = phaseState(p)
    if (body.phase !== state.next && body.phase !== state.previous) return fail(res, 409, 'phase_step', 'a project moves one phase at a time')
    if (body.phase === state.next && !state.next_checks.every(check => check.ok)) {
      return json(res, 409, { code: 'phase_gate', message: 'the gate has unmet checks', details: { checks: state.next_checks } })
    }
    PHASE_OF.set(p.id, body.phase)
    CHARTER_STATE.set(p.id, { charter: entry.charter, updated_at: `v${Number(entry.updated_at.slice(1)) + 1}` })
    return json(res, 200, projectDetail(p))
  }
  if (method === 'POST' && path === '/api/v1/__mock/reset-charters') {
    seedReviewCharters()
    PHASE_OF.clear()
    COPIES.length = 0
    SETTINGS.require_charter_approval = false
    for (const key of TOOL_KEYS) SETTINGS[`${key}_tool_policy`] = 'optional'
    PROJECT_CORE.clear()
    PROJECT_PREFERENCES.clear()
    for (const id of [1,2,3,8001,8002]) PROJECT_PREFERENCES.set(id,{planning:true,governance:true,finance:true})
    return json(res, 200, { ok: true })
  }
  if (method === 'PATCH' && path === '/api/v1/settings/projects') {
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    const next={...SETTINGS,...body}
    if ((next.require_charter_approval || next.change_control_mode === 'required' || next.baseline_gate === 'required') && next.governance_tool_policy !== 'enabled') return fail(res,422,'invalid','mandatory governance requires company-enabled governance')
    if (next.baseline_gate === 'required' && next.planning_tool_policy !== 'enabled') return fail(res,422,'invalid','mandatory baseline requires company-enabled planning')
    Object.assign(SETTINGS, body)
    return json(res, 200, SETTINGS)
  }
  const project = match(path, '/api/v1/projects/:id')
  if (method === 'PATCH' && project) {
    const p = allProjects().find(item => String(item.id) === project.id)
    if (!p) return fail(res,404,'not_found','project not found')
    if (!p.can_manage) return fail(res,403,'forbidden','not allowed')
    const body=JSON.parse(await readBody(req) || '{}');const entry=stateOf(p)
    if (body.expected_updated_at && body.expected_updated_at !== entry.updated_at) return fail(res,409,'stale_write','project changed')
    if (body.charter && !toolsOf(p).governance.enabled) return fail(res,403,'forbidden','governance is unavailable')
    if (body.tool_preferences && Object.keys(body.tool_preferences).some(key=>!TOOL_KEYS.includes(key) || SETTINGS[`${key}_tool_policy`] !== 'optional')) return fail(res,403,'forbidden','tool policy changed')
    const core={...(PROJECT_CORE.get(p.id) ?? {})}
    for(const key of ['description','success_criteria','date_start','privacy_visibility']) if(key in body)core[key]=body[key]
    if(body.objectives)core.objectives=body.objectives.map((row,index)=>({id:index+1,goal:row.goal,metric:row.metric ?? '',target:row.target ?? ''}))
    PROJECT_CORE.set(p.id,core)
    for(const key of ['name','allow_task_dependencies'])if(key in body)p[key]=body[key]
    if('date_end' in body || 'date' in body)p.date_end=body.date_end ?? body.date ?? null
    if(body.tool_preferences)PROJECT_PREFERENCES.set(p.id,{...(PROJECT_PREFERENCES.get(p.id) ?? {}),...body.tool_preferences})
    const write={...body.charter}
    for (const [field, target] of [['type_id','type'],['owning_unit_id','owning_unit'],['sponsor_id','sponsor']]) {
      if (field in write) {
        const id=write[field]
        write[target]=id ? {id,name:target==='sponsor' ? PERSON_NAMES[id] ?? 'Admin' : target==='type' ? 'داخلي' : 'مكتب المشاريع',...(target==='type'?{charter_steps:[]}:{} )} : null
        delete write[field]
      }
    }
    const charter={...entry.charter,...write}
    if(body.charter && entry.charter.state === 'approved' && SETTINGS.require_charter_approval)charter.state='draft'
    CHARTER_STATE.set(p.id,{charter,updated_at:`v${Number(entry.updated_at.slice(1))+1}`})
    return json(res,200,projectDetail(p))
  }
  if (method === 'GET' && project) {
    const p = allProjects().find(item => String(item.id) === project.id)
    if (!p) return fail(res, 404, 'not_found', 'project not found')
    return json(res, 200, projectDetail(p))
  }
  const copy = match(path, '/api/v1/projects/:id/copy')
  if (method === 'POST' && copy) {
    const source = PROJECTS.find(item => String(item.id) === copy.id)
    if (!source) return fail(res, 404, 'not_found', 'project not found')
    let body = {}
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
    const name = typeof body.name === 'string' ? body.name.trim() : ''
    if (!name || !/^\d{4}-\d{2}-\d{2}$/.test(String(body.start_date))) return fail(res, 422, 'invalid', 'name and start_date are required')
    // Copies live outside PROJECTS so list-based specs keep their three rows; only direct links reach them.
    const created = { ...source, id: 900 + COPIES.length, name, status: null, progress: 0, closed_task_count: 0, active: true }
    PROJECT_PREFERENCES.set(created.id,{...(PROJECT_PREFERENCES.get(source.id) ?? {})})
    PROJECT_CORE.set(created.id,{...(PROJECT_CORE.get(source.id) ?? {}),date_start:body.start_date})
    COPIES.push(created)
    return json(res, 201, { ...projectDetail(created), date_start: body.start_date })
  }
  if (method === 'GET' && match(path, '/api/v1/projects/:id/followers')) return json(res, 200, [{ id: 2, name: 'Admin' }])
  if (method === 'GET' && match(path, '/api/v1/projects/:id/milestones')) return json(res, 200, { items: [], total: 0 })
  if (method === 'GET' && match(path, '/api/v1/projects/:id/updates')) return json(res, 200, { items: [], total: 0 })
  if (method === 'GET' && path === '/api/v1/hr/employees') return json(res, 200, { items: [], total: 0 })
  if (method === 'GET' && path === '/api/v1/document-contexts/department/2') return json(res, 200, { items: [], total: 0 })
  if (method === 'GET' && path === '/api/v1/hr/departments') return json(res, 200, { items: [], total: 0 })
  if (method === 'GET' && path === '/api/v1/admin/users') return json(res, 200, { items: [], total: 0 })
  if (method === 'GET' && path === '/api/v1/admin/roles') return json(res, 200, { items: [], total: 0 })
  if (method === 'GET' && path === '/api/v1/admin/support-access') return json(res, 200, { support_access_enabled: true, approval_settings: false, version: 'p1-v1' })
  if (method === 'PATCH' && path === '/api/v1/admin/support-access') {
    const { support_access_enabled, approval_settings } = JSON.parse(await readBody(req))
    return json(res, 200, { support_access_enabled, approval_settings, version: 'p1-v2' })
  }
  if (method === 'GET' && path === '/api/v1/chat/conversations') return json(res, 200, { items: [], total: 0 })
  if (method === 'GET' && path === '/api/v1/me/personal-stages') return json(res, 200, { items: [], total: 0 })
  if (method === 'GET' && path === '/api/v1/people') return json(res, 200, [{ id: 5, name: 'نورة الحربي', user_id: 5 }, { id: 6, name: 'سارة محمد', user_id: 6 }])
  if (method === 'GET' && path === '/api/v1/tags') return json(res, 200, { items: [], total: 0 })
  if (method === 'GET' && path === '/api/v1/settings/projects') return json(res, 200, SETTINGS)
  if (method === 'GET' && path === '/api/v1/settings/projects/create-defaults') {
    return json(res, 200, { require_manager_on_create: SETTINGS.require_manager_on_create, require_end_date_on_create: SETTINGS.require_end_date_on_create, default_completion_approval: SETTINGS.default_completion_approval, default_manager_id: 2 })
  }
  if (method === 'GET' && path === '/api/v1/project-charter/defaults') return json(res, 200, { currency: null })
  if (method === 'GET' && path === '/api/v1/project-charter/catalogs/types') {
    return json(res, 200, { items: [{ id: 1, name: 'داخلي', sequence: 1, active: true }], total: 1 })
  }
  if (method === 'GET' && path === '/api/v1/project-charter/catalogs/owning-units') {
    return json(res, 200, { items: [{ id: 1, name: 'مكتب المشاريع', sequence: 1, active: true }], total: 1 })
  }

  return fail(res, 404, 'not_found', `unknown path ${method} ${path}`)
}

const server = http.createServer((req, res) => {
  const commercialUrl = new URL(req.url, 'http://mock.local')
  if (commercialUrl.pathname.startsWith('/v1/') && handleCommercial(req, res, commercialUrl)) return
  handle(req, res).catch((err) => {
    fail(res, 500, 'server_error', String(err?.message || err))
  })
})

server.on('upgrade', (req, socket) => {
  // Browsers can reset the upgraded connection when a page closes. This
  // expected peer disconnect must not stop the shared HTTP fixture service.
  socket.on('error', (error) => {
    if (error.code !== 'ECONNRESET') throw error
    socket.destroy()
  })
  const url = new URL(req.url || '/', `http://127.0.0.1:${PORT}`)
  if (url.pathname !== '/websocket') {
    socket.write('HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n')
    socket.destroy()
    return
  }
  const key = req.headers['sec-websocket-key']
  if (!key) {
    socket.write('HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n')
    socket.destroy()
    return
  }
  const accept = crypto.createHash('sha1').update(String(key) + WS_MAGIC).digest('base64')
  socket.write(
    'HTTP/1.1 101 Switching Protocols\r\n'
    + 'Upgrade: websocket\r\n'
    + 'Connection: Upgrade\r\n'
    + `Sec-WebSocket-Accept: ${accept}\r\n\r\n`,
  )
})

server.listen(PORT, '127.0.0.1', () => {
  process.stdout.write(`mock listening 127.0.0.1:${PORT}\n`)
})
