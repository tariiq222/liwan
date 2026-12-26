import { HrInsuranceBellKindSchema, HrLeaveBellKindSchema, HrOnboardingStepBellKindSchema, HrWarningBellKindSchema } from '@liwan/contracts'
import type { AppContextLink, AppManifest } from '../types'
import { hrBellHref, hrBellTitleInApp } from './bell'
import { hrPersonalEntries } from './personal'
import { leaveApprovalAttention, leaveCancellationAttention } from './attention'
import { hrSectionActive, hrSectionOf, hrSectionTarget, type HrSection } from './routes'

const plus = 'i-lucide-plus'
// Each area pins its own create action; the employee directory is the fallback.
const AREA_CREATE: Array<[prefix: string, link: AppContextLink]> = [
  ['/hr/leave', { id: 'new-allocation', labelKey: 'hr.leave.allocate', icon: plus, to: '/hr/leave/allocations/new', capability: 'hr.leave.manage', pinned: true, decision: true }],
  ['/hr/departments', { id: 'new-department', labelKey: 'hr.depts.new', icon: plus, to: '/hr/departments/new', capability: 'hr.departments.manage', pinned: true }],
  ['/hr/recruitment', { id: 'new-applicant', labelKey: 'hrRecruitment.newApplicant', icon: plus, to: '/hr/recruitment/new', capability: 'hr.recruitment.manage', pinned: true }],
  ['/hr/shifts', { id: 'new-shift', labelKey: 'hrShifts.new', icon: plus, to: '/hr/shifts/new', capability: 'hr.shifts.manage', pinned: true }],
  ['/hr/onboarding', { id: 'new-onboarding', labelKey: 'hrOnboarding.runs.new', icon: plus, to: '/hr/onboarding/new', capability: 'hr.onboarding.manage', pinned: true }],
  ['/hr/offboarding', { id: 'new-departure', labelKey: 'hrOffboarding.departures.new', icon: plus, to: '/hr/offboarding/new', capability: 'hr.offboarding.manage', pinned: true }],
  ['/hr/assets', { id: 'new-asset', labelKey: 'hrAssets.new', icon: plus, to: '/hr/assets/new', capability: 'hr.assets.manage', pinned: true }],
  ['/hr/warnings', { id: 'new-warning', labelKey: 'hrWarnings.new', icon: plus, to: '/hr/warnings/new', capability: 'hr.warnings.manage', pinned: true }],
  ['/hr/insurance', { id: 'new-insurance-enrollment', labelKey: 'hrInsurance.newEnrollment', icon: plus, to: '/hr/insurance/enrollments/new', capability: 'hr.insurance.manage', pinned: true }],
  ['/hr/expenses', { id: 'new-expense', labelKey: 'hrExpenses.new', icon: plus, to: '/hr/expenses/new', capability: 'hr.expenses.submit', pinned: true }],
  ['/hr/custody', { id: 'new-custody', labelKey: 'hrExpenses.custody.new', icon: plus, to: '/hr/custody/new', capability: 'hr.custody.manage', pinned: true }],
  ['/hr/payroll', { id: 'new-payroll-run', labelKey: 'hrPayroll.runs.new', icon: plus, to: '/hr/payroll/new', capability: 'hr.payroll.manage', pinned: true }],
]
const NEW_EMPLOYEE: AppContextLink = { id: 'new-employee', labelKey: 'hr.directory.newEmployee', icon: plus, to: '/hr/employees/new', capability: 'hr.employees.manage', pinned: true }

function createLink(path?: string): AppContextLink {
  return AREA_CREATE.find(([prefix]) => path?.startsWith(prefix))?.[1] ?? NEW_EMPLOYEE
}

const areaTargets = ['/hr/recruitment', '/hr/shifts', '/hr/onboarding', '/hr/offboarding', '/hr/assets', '/hr/warnings', '/hr/insurance', '/hr/expenses', '/hr/custody']

// Everyone who works with claims opens the claims list; the server shows each reader what his role covers.
const EXPENSE_READERS = ['hr.expenses.approve', 'hr.expenses.post', 'hr.expenses.config']

const section = (id: HrSection, labelKey: string, icon: AppContextLink['icon'], to: string, capability: string, feature?: string): AppContextLink =>
  ({ id: `section-${id}`, labelKey, icon, to, capability, within: hrSectionTarget(id), ...(feature ? { feature } : {}) })

// Each section opens its first page. A section is hidden when the identity cannot open that page.
const SECTIONS: AppContextLink[] = [
  section('hiring', 'hr.nav.hiring', 'i-lucide-user-search', '/hr/recruitment', 'hr.recruitment.read'),
  section('people', 'hr.nav.people', 'i-lucide-id-card', '/hr', 'hr.employees.read'),
  section('time', 'hr.nav.time', 'i-lucide-calendar-clock', '/hr/leave', 'hr.leave.read'),
  section('pay', 'hr.nav.pay', 'i-lucide-banknote', '/hr/payroll', 'hr.payroll.read', 'hr.payroll'),
  { ...section('expenses', 'hrExpenses.nav.section', 'i-lucide-receipt', '/hr/expenses', 'hr.expenses.submit', 'hr.expenses'), anyCapabilities: EXPENSE_READERS },
]

const page = (id: string, labelKey: string, icon: AppContextLink['icon'], to: string, capability: string, owner: HrSection, feature?: string, anyCapabilities?: string[]): AppContextLink =>
  ({ id, labelKey, icon, to, capability, ...(anyCapabilities ? { anyCapabilities } : {}), section: SECTIONS.find(link => link.id === `section-${owner}`)!.labelKey, ...(feature ? { feature } : {}) })

const SUB_LISTS: Record<HrSection, AppContextLink[]> = {
  hiring: [
    page('recruitment', 'hrRecruitment.applicants', 'i-lucide-user-search', '/hr/recruitment', 'hr.recruitment.read', 'hiring'),
    page('recruitment-jobs', 'hrRecruitment.jobs.title', 'i-lucide-briefcase', '/hr/recruitment/jobs', 'hr.recruitment.read', 'hiring'),
  ],
  people: [
    page('employees', 'nav.employees', 'i-lucide-users', '/hr', 'hr.employees.read', 'people'),
    page('departments', 'nav.departments', 'i-lucide-network', '/hr/departments', 'hr.departments.read', 'people'),
    page('onboarding', 'nav.onboarding', 'i-lucide-user-plus', '/hr/onboarding', 'hr.onboarding.read', 'people'),
    page('offboarding', 'nav.offboarding', 'i-lucide-user-minus', '/hr/offboarding', 'hr.offboarding.read', 'people'),
    page('assets', 'nav.assets', 'i-lucide-laptop', '/hr/assets', 'hr.assets.read', 'people'),
    page('warnings', 'nav.warnings', 'i-lucide-triangle-alert', '/hr/warnings', 'hr.warnings.read', 'people'),
    page('insurance', 'nav.insurance', 'i-lucide-heart-pulse', '/hr/insurance', 'hr.insurance.read', 'people'),
    page('reports', 'hr.reports.title', 'i-lucide-chart-pie', '/hr/reports', 'hr.employees.manage', 'people'),
  ],
  time: [
    page('leave', 'nav.leave', 'i-lucide-calendar-days', '/hr/leave', 'hr.leave.read', 'time', 'hr.leave'),
    page('shifts', 'nav.shifts', 'i-lucide-calendar-clock', '/hr/shifts', 'hr.shifts.read', 'time'),
  ],
  pay: [
    page('payroll', 'nav.payroll', 'i-lucide-banknote', '/hr/payroll', 'hr.payroll.read', 'pay', 'hr.payroll'),
  ],
  expenses: [
    page('expenses', 'hrExpenses.title', 'i-lucide-receipt', '/hr/expenses', 'hr.expenses.submit', 'expenses', 'hr.expenses', EXPENSE_READERS),
    page('custody', 'hrExpenses.custody.title', 'i-lucide-hand-coins', '/hr/custody', 'hr.custody.manage', 'expenses', 'hr.custody', ['hr.expenses.submit']),
  ],
}

const manifest: AppManifest = {
  id: 'hr',
  feature: 'hr.enabled',
  routePrefixes: ['/hr', '/account/profile', '/account/leave', '/account/pay', '/account/assets', '/account/schedule', '/account/warnings', '/account/insurance', '/account/onboarding'],
  appCard: { category: 'team', plan: 'addon', surface: 'coral' },
  rail: [{ id: 'hr', labelKey: 'nav.hr', shortLabelKey: 'nav.rail.hr', icon: 'i-lucide-users', to: '/hr', order: 50 }],
  nav: [
    { to: '/hr', labelKey: 'nav.employees', icon: 'i-lucide-users', shortcut: '3', goKey: 'e', capability: 'hr.employees.read' },
    { to: '/hr/departments', labelKey: 'nav.departments', icon: 'i-lucide-network', shortcut: '5', goKey: 'd', capability: 'hr.departments.read' },
    { to: '/hr/recruitment', labelKey: 'nav.recruitment', icon: 'i-lucide-user-search', shortcut: '', capability: 'hr.recruitment.read' },
    { to: '/hr/onboarding', labelKey: 'nav.onboarding', icon: 'i-lucide-user-plus', shortcut: '', capability: 'hr.onboarding.read' },
    { to: '/hr/offboarding', labelKey: 'nav.offboarding', icon: 'i-lucide-user-minus', shortcut: '', capability: 'hr.offboarding.read' },
    { to: '/hr/leave', labelKey: 'nav.leave', icon: 'i-lucide-calendar-days', shortcut: 's', goKey: 'l', capability: 'hr.leave.read' },
    { to: '/hr/shifts', labelKey: 'nav.shifts', icon: 'i-lucide-calendar-clock', shortcut: '', capability: 'hr.shifts.read' },
    { to: '/hr/assets', labelKey: 'nav.assets', icon: 'i-lucide-laptop', shortcut: '', capability: 'hr.assets.read' },
    { to: '/hr/warnings', labelKey: 'nav.warnings', icon: 'i-lucide-triangle-alert', shortcut: '', capability: 'hr.warnings.read' },
    { to: '/hr/insurance', labelKey: 'nav.insurance', icon: 'i-lucide-heart-pulse', shortcut: '', capability: 'hr.insurance.read' },
    { to: '/hr/payroll', labelKey: 'nav.payroll', icon: 'i-lucide-banknote', shortcut: '', capability: 'hr.payroll.read' },
    { to: '/hr/expenses', labelKey: 'hrExpenses.title', icon: 'i-lucide-receipt', shortcut: '', capability: 'hr.expenses.submit', anyCapabilities: EXPENSE_READERS },
    { to: '/hr/custody', labelKey: 'hrExpenses.custody.title', icon: 'i-lucide-hand-coins', shortcut: '', capability: 'hr.custody.manage', anyCapabilities: ['hr.expenses.submit'], feature: 'hr.custody' },
    { to: '/hr/reports', labelKey: 'hr.reports.title', icon: 'i-lucide-chart-pie', shortcut: 'r', capability: 'hr.employees.manage' },
  ],
  // The application's settings are one page under Settings > Applications; payroll is its first card.
  settings: {
    id: 'hr', labelKey: 'nav.hr', icon: 'i-lucide-users', to: '/settings/apps/hr',
    domain: 'hr', tint: 'coral',
    parts: [
      { id: 'leave', labelKey: 'hr.leaveSettings.title', icon: 'i-lucide-calendar-x', capability: 'hr.leave.config', feature: 'hr.leave' },
      { id: 'payroll', labelKey: 'hrPayroll.settings.title', icon: 'i-lucide-settings-2', capability: 'hr.payroll.read' },
      { id: 'audit', labelKey: 'hrPayroll.audit.title', icon: 'i-lucide-history', capability: 'hr.payroll.audit.read', to: '/settings/apps/hr/audit' },
      { id: 'shifts', labelKey: 'hr.shiftSettings.title', icon: 'i-lucide-calendar-clock', capability: 'hr.shifts.manage' },
      { id: 'warnings', labelKey: 'hrWarnings.settings.title', icon: 'i-lucide-triangle-alert', capability: 'hr.warnings.manage' },
      { id: 'insurance', labelKey: 'hrInsurance.settings.title', icon: 'i-lucide-heart-pulse', capability: 'hr.insurance.manage' },
      { id: 'expenses', labelKey: 'hrExpenses.settings.title', icon: 'i-lucide-receipt', capability: 'hr.expenses.config', feature: 'hr.expenses' },
      { id: 'branch-access', labelKey: 'access.branches.strict.hr.title', icon: 'i-lucide-git-branch', capability: 'hr.employees.manage' },
    ],
    // The page's three calm tabs (leave & shifts, payroll & benefits, and HR settings including the payroll audit entry).
    groups: [
      { id: 'leave', labelKey: 'settings.domains.hr.tabs.leave', parts: ['leave', 'shifts'] },
      { id: 'payroll', labelKey: 'settings.domains.hr.tabs.payroll', parts: ['payroll', 'insurance', 'expenses'] },
      { id: 'settings', labelKey: 'settings.domains.hr.tabs.settings', parts: ['warnings', 'branch-access', 'audit'] },
    ],
  },
  // The pinned create follows the open area. The four section links stay on screen in every page of the application;
  // the open section's pages follow in the sub-list card under its own heading.
  contextLinks: path => [createLink(path), ...SECTIONS, ...SUB_LISTS[hrSectionOf(path)]],
  landing: [
    { path: '/hr', capability: 'hr.employees.read' },
    { path: '/hr/departments', capability: 'hr.departments.read' },
    { path: '/hr/leave', capability: 'hr.leave.read' },
    { path: '/hr/recruitment', capability: 'hr.recruitment.read' },
    { path: '/hr/shifts', capability: 'hr.shifts.read' },
    { path: '/hr/onboarding', capability: 'hr.onboarding.read' },
    { path: '/hr/offboarding', capability: 'hr.offboarding.read' },
    { path: '/hr/assets', capability: 'hr.assets.read' },
    { path: '/hr/warnings', capability: 'hr.warnings.read' },
    { path: '/hr/insurance', capability: 'hr.insurance.read' },
    { path: '/hr/payroll', capability: 'hr.payroll.read' },
    { path: '/hr/expenses', capability: 'hr.expenses.submit', anyCapabilities: EXPENSE_READERS },
  ],
  attention: [leaveApprovalAttention, leaveCancellationAttention],
  bell: {
    capabilities: ['hr.employees.read'],
    kinds: [...HrLeaveBellKindSchema.options, HrOnboardingStepBellKindSchema.value, HrWarningBellKindSchema.value, HrInsuranceBellKindSchema.value].map(kind => ({ kind, href: hrBellHref, title: hrBellTitleInApp })),
  },
  personal: hrPersonalEntries,
  commands: [
    { id: 'hr.new-employee', labelKey: 'hr.directory.newEmployee', icon: 'i-lucide-users', to: '/hr/employees/new', capability: 'hr.employees.manage' },
    { id: 'hr.new-department', labelKey: 'hr.depts.new', icon: 'i-lucide-network', to: '/hr/departments/new', capability: 'hr.departments.manage' },
    { id: 'hr.new-leave', labelKey: 'hr.leave.new', icon: 'i-lucide-calendar-days', to: '/account/leave/new', capability: 'hr.leave.request' },
    { id: 'hr.new-applicant', labelKey: 'hrRecruitment.newApplicant', icon: 'i-lucide-user-search', to: '/hr/recruitment/new', capability: 'hr.recruitment.manage' },
    { id: 'hr.new-shift', labelKey: 'hrShifts.new', icon: 'i-lucide-calendar-clock', to: '/hr/shifts/new', capability: 'hr.shifts.manage' },
    { id: 'hr.new-onboarding', labelKey: 'hrOnboarding.runs.new', icon: 'i-lucide-user-plus', to: '/hr/onboarding/new', capability: 'hr.onboarding.manage' },
    { id: 'hr.new-departure', labelKey: 'hrOffboarding.departures.new', icon: 'i-lucide-user-minus', to: '/hr/offboarding/new', capability: 'hr.offboarding.manage' },
    { id: 'hr.new-asset', labelKey: 'hrAssets.new', icon: 'i-lucide-laptop', to: '/hr/assets/new', capability: 'hr.assets.manage' },
    { id: 'hr.new-expense', labelKey: 'hrExpenses.new', icon: 'i-lucide-receipt', to: '/hr/expenses/new', capability: 'hr.expenses.submit' },
    { id: 'hr.new-custody', labelKey: 'hrExpenses.custody.new', icon: 'i-lucide-hand-coins', to: '/hr/custody/new', capability: 'hr.custody.manage' },
    { id: 'hr.new-payroll-run', labelKey: 'hrPayroll.runs.new', icon: 'i-lucide-banknote', to: '/hr/payroll/new', capability: 'hr.payroll.manage' },
  ],
  subFeatures: {
    'hr.leave.': 'hr.leave',
    'hr.recruitment.': 'hr.recruitment',
    'hr.shifts.': 'hr.shifts',
    'hr.onboarding.': 'hr.onboarding',
    'hr.offboarding.': 'hr.offboarding',
    'hr.assets.': 'hr.assets',
    'hr.warnings.': 'hr.warnings',
    'hr.insurance.': 'hr.insurance',
    'hr.payroll.': 'hr.payroll',
    'hr.expenses.': 'hr.expenses',
    'hr.custody.': 'hr.custody',
  },
  routeCapabilities: [
    { pattern: /^\/hr\/documents\/(?:employee|department)-[1-9]\d*$/, capability: 'documents.items.read', capabilityFeature: 'hr.enabled' },
    { pattern: /^\/settings\/apps\/hr\/leave-approval\/edit$/, capability: "hr.leave.config", feature: 'hr.leave' },
    { pattern: /^\/account\/profile$/, capability: 'hr.employees.read' },
    { pattern: /^\/account\/leave\/new$/, capability: 'hr.leave.request', requiredCapabilities: ['hr.employees.read'], feature: 'hr.leave' },
    { pattern: /^\/account\/leave(?:\/[^/]+)?$/, capability: 'hr.leave.read', requiredCapabilities: ['hr.employees.read'], feature: 'hr.leave' },
    { pattern: /^\/account\/pay(?:\/[^/]+)?$/, capability: 'hr.employees.read', feature: 'hr.payroll' },
    { pattern: /^\/account\/assets$/, capability: 'hr.employees.read', feature: 'hr.assets' },
    { pattern: /^\/account\/schedule$/, capability: 'hr.employees.read', feature: 'hr.shifts' },
    { pattern: /^\/account\/warnings$/, capability: 'hr.employees.read', feature: 'hr.warnings' },
    { pattern: /^\/account\/insurance$/, capability: 'hr.employees.read', feature: 'hr.insurance' },
    { pattern: /^\/account\/onboarding$/, capability: 'hr.employees.read', feature: 'hr.onboarding' },
    { pattern: /^\/hr\/recruitment\/(?:.+\/)?new$/, capability: 'hr.recruitment.manage' },
    { pattern: /^\/hr\/recruitment(?:\/|$)/, capability: 'hr.recruitment.read' },
    { pattern: /^\/hr\/shifts\/(?:.+\/)?new$/, capability: 'hr.shifts.manage' },
    { pattern: /^\/hr\/shifts(?:\/|$)/, capability: 'hr.shifts.read' },
    { pattern: /^\/hr\/onboarding\/(?:.+\/)?new$/, capability: 'hr.onboarding.manage' },
    { pattern: /^\/hr\/onboarding(?:\/|$)/, capability: 'hr.onboarding.read' },
    { pattern: /^\/hr\/offboarding\/(?:.+\/)?new$/, capability: 'hr.offboarding.manage' },
    { pattern: /^\/hr\/offboarding(?:\/|$)/, capability: 'hr.offboarding.read' },
    { pattern: /^\/hr\/assets\/(?:.+\/)?new$/, capability: 'hr.assets.manage' },
    { pattern: /^\/hr\/assets(?:\/|$)/, capability: 'hr.assets.read' },
    // A direct manager issues and opens his own drafts without hr.warnings.*: the create panel gates on the server's
    // `can_issue` and the record answers 403/404 to anyone else, so any employee reader may reach both routes; only the list needs hr.warnings.read.
    { pattern: /^\/hr\/warnings\/new$/, capability: 'hr.employees.read', feature: 'hr.warnings' },
    { pattern: /^\/hr\/warnings\/\d+$/, capability: 'hr.employees.read', feature: 'hr.warnings' },
    { pattern: /^\/hr\/warnings(?:\/|$)/, capability: 'hr.warnings.read' },
    { pattern: /^\/hr\/insurance\/(?:enrollments|plans)\/new$/, capability: 'hr.insurance.manage' },
    { pattern: /^\/hr\/insurance(?:\/|$)/, capability: 'hr.insurance.read' },
    { pattern: /^\/hr\/leave\/allocations(?:\/|$)/, capability: 'hr.leave.manage', feature: 'hr.leave' },
    // The list is an administration page for approvers and managers. A time-off approver without hr.leave.approve decides inline on the
    // record, and the server scopes what each reader may open, so the record stays reachable with hr.leave.read alone.
    { pattern: /^\/hr\/leave\/?$/, capability: 'hr.leave.read', anyCapabilities: ['hr.leave.approve', 'hr.leave.manage'], feature: 'hr.leave' },
    { pattern: /^\/hr\/leave\//, capability: 'hr.leave.read', feature: 'hr.leave' },
    // The page renders its own managers-only message (SharedForbiddenState) instead of the generic 403 page.
    { pattern: /^\/hr\/reports$/, capability: 'hr.employees.read' },
    { pattern: /^\/hr\/employees\/[^/]+\/compensation$/, capability: 'hr.payroll.manage', feature: 'hr.payroll' },
    { pattern: /^\/hr\/payroll\/new$/, capability: 'hr.payroll.manage', feature: 'hr.payroll' },
    { pattern: /^\/hr\/payroll(?:\/|$)/, capability: 'hr.payroll.read', feature: 'hr.payroll' },
    { pattern: /^\/hr\/expenses\/new$/, capability: 'hr.expenses.submit', feature: 'hr.expenses' },
    { pattern: /^\/hr\/expenses(?:\/|$)/, capability: 'hr.expenses.submit', anyCapabilities: EXPENSE_READERS, match: 'any', feature: 'hr.expenses' },
    { pattern: /^\/hr\/custody\/new$/, capability: 'hr.custody.manage', feature: 'hr.custody' },
    { pattern: /^\/hr\/custody(?:\/|$)/, capability: 'hr.custody.manage', anyCapabilities: ['hr.expenses.submit'], match: 'any', feature: 'hr.custody' },
    { pattern: /^\/hr\/employees\/(new|[^/]+\/edit)$/, capability: 'hr.employees.manage' },
    { pattern: /^\/hr\/departments\/(new|[^/]+\/edit)$/, capability: 'hr.departments.manage' },
    { pattern: /^\/hr\/employees\/[^/]+\/access$/, capability: 'access.users.grant' },
  ],
  isNavActive(path, target) {
    const inSection = hrSectionActive(path, target)
    if (inSection !== undefined) return inSection
    // Create forms (`.../new`) belong to the pinned create link, not to a list entry.
    if (target === '/hr') return path === '/hr' || (path.startsWith('/hr/employees/') && path !== '/hr/employees/new')
    if (target === '/hr/payroll') return path === target || path.startsWith(`${target}/`)
    // The applicants page is the recruitment list; the jobs pages are their own entry.
    if (target === '/hr/recruitment') return path === target || (path.startsWith(`${target}/`) && !path.startsWith('/hr/recruitment/jobs'))
    if (target === '/hr/recruitment/jobs') return path === target || path.startsWith(`${target}/`)
    if (areaTargets.includes(target)) return path === target || path.startsWith(`${target}/`)
    if (target === '/hr/leave') return path === target || path === '/hr/leave/allocations' || path.startsWith('/hr/leave/allocations/')
    if (target === '/hr/departments') return path === target || (path.startsWith(`${target}/`) && path !== '/hr/departments/new')
    return undefined
  },
}
export default manifest
