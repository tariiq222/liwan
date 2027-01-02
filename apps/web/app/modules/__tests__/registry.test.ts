import { describe, expect, it } from 'vitest'
import { KNOWN_CAPABILITIES, MeSchema } from '@liwan/contracts'
import { canUse, capabilityAllowed, featureForCapability, featureForPath, hasFeature, isWriteCapability, moduleOpen, subFeatureForCapability } from '../registry'
import { firstAllowedPath, postLoginPath } from '../../utils/accessPolicy'
import { useNav } from '../../composables/nav/shellModules'

const caps = ['pmo.tasks.read', 'pmo.projects.read', 'meetings.read', 'hr.employees.read']
const withdrawnPmo = {
  role: 'employee',
  capabilities: caps,
  modules: ['liwan_pmo', 'liwan_hr'],
  entitlements: { 'pmo.enabled': false, 'meetings.enabled': true, 'hr.enabled': true, 'chat.enabled': false },
  platform: {
    readable_features: ['meetings.enabled', 'hr.enabled'],
    writable_features: ['meetings.enabled', 'hr.enabled'],
  },
}

describe('moduleOpen', () => {
  /** `included` is what the policy enables, whatever the lifecycle; it defaults to what may be written. */
  const open = (readable: string[], writable: string[], included = writable, key = 'inbox.team') => moduleOpen(
    (feature, level = false) => (level === 'included' ? included : level ? writable : readable).includes(feature), key, 'inbox.enabled')
  const both = ['inbox.enabled', 'inbox.team']

  it('is closed for a module that is not held, or kept for reading while the tenant may write the application', () => {
    expect(open(both, both)).toBe(true)
    expect(open(['inbox.enabled'], ['inbox.enabled'])).toBe(false)
    expect(open(both, ['inbox.enabled'])).toBe(false)
  })

  it('keeps another module as it is on a tenant that can only read', () => {
    const flows = ['inbox.enabled', 'inbox.flows']
    expect(open(flows, [], ['inbox.enabled'], 'inbox.flows')).toBe(true)
    expect(open(['inbox.enabled'], [], ['inbox.enabled'], 'inbox.flows')).toBe(false)
  })

  it('lets the policy alone decide the teams, not the lifecycle', () => {
    // Unpaid or expired: nothing is written.
    expect(open(both, [], both)).toBe(true)
    expect(open(both, [], ['inbox.enabled'])).toBe(false)
    // The whole application off widens nobody's view: the teams of the readable history stay.
    expect(open(both, [], [])).toBe(true)
  })
})

describe('module registry', () => {
  it('hides withdrawn project navigation while keeping meetings', () => {
    expect(hasFeature(withdrawnPmo, 'pmo.enabled')).toBe(false)
    expect(useNav(withdrawnPmo).map(item => item.to)).toEqual([
      '/', '/meetings', '/meetings/follow-up', '/meetings/calendar', '/meetings/series', '/hr',
    ])
    expect(firstAllowedPath(withdrawnPmo)).toBe('/meetings')
    expect(postLoginPath(withdrawnPmo, '/projects')).toBe('/')
  })
  it('does not hide modules when the payload has no tenant policy', () => {
    expect(useNav({ capabilities: caps }).map(item => item.to)).toContain('/projects')
  })
  it('lands a parsed task-reader identity with pmo enabled on /tasks', () => {
    const me = MeSchema.parse({
      id: 1, name: 'Admin', login: 'admin', email: '', lang: 'ar_001', tz: '',
      role: 'admin', company: { id: 1, name: 'liwan' }, companies: [{ id: 1, name: 'liwan' }], home_company_id: 1,
      roles: [], capabilities: ['pmo.tasks.read'], home_capabilities: ['pmo.tasks.read'], access_policy_version: 1,
      modules: ['liwan_pmo'],
      entitlements: { 'pmo.enabled': true },
      platform: {
        schema_version: 1, policy_revision: 1, is_demo: false, demo_expires_at: null, state: 'active',
        valid_until: null, read_only: false,
        readable_features: ['pmo.enabled'], writable_features: ['pmo.enabled'],
      },
      terminology: { ar: {}, en: {} },
    })
    expect(firstAllowedPath(me)).toBe('/tasks')
    expect(postLoginPath(me, undefined)).toBe('/')
  })
  it('maps write routes to the owning feature', () => {
    expect(featureForPath('/projects/new')).toBe('pmo.enabled')
    expect(canUse(withdrawnPmo, 'pmo.projects.create', true)).toBe(false)
    expect(canUse(withdrawnPmo, 'meetings.create', true)).toBe(true)
  })
})

// The client gate of every capability before the derivation (registry.ts at 1aa7c4b4):
// [capability, feature, write]. meetings.manage is the one intended change (ruling 4).
const TODAY: ReadonlyArray<readonly [string, string | null, boolean]> = [
  ['access.users.read', null, false], ['access.users.grant', null, true],
  ['access.users.assign_roles', null, true], ['access.users.disable', null, true],
  ['access.users.reset_password', null, true], ['access.roles.read', null, false],
  ['access.roles.manage', null, true], ['access.audit.read', null, false],
  ['hr.employees.read', 'hr.enabled', false], ['hr.employees.manage', 'hr.enabled', true],
  ['hr.employees.archive', 'hr.enabled', true], ['hr.employees.access_status.read', 'hr.enabled', false],
  ['hr.departments.read', 'hr.enabled', false], ['hr.departments.manage', 'hr.enabled', true],
  ['hr.leave.read', 'hr.enabled', false], ['hr.leave.request', 'hr.enabled', true],
  ['hr.leave.approve', 'hr.enabled', true], ['hr.leave.manage', 'hr.enabled', true],
  ['hr.recruitment.read', 'hr.enabled', false], ['hr.recruitment.manage', 'hr.enabled', true],
  ['hr.shifts.read', 'hr.enabled', false], ['hr.shifts.manage', 'hr.enabled', true],
  ['hr.onboarding.read', 'hr.enabled', false], ['hr.onboarding.manage', 'hr.enabled', true],
  ['hr.offboarding.read', 'hr.enabled', false], ['hr.offboarding.manage', 'hr.enabled', true],
  ['hr.assets.read', 'hr.enabled', false], ['hr.assets.manage', 'hr.enabled', true],
  ['hr.warnings.read', 'hr.enabled', false], ['hr.warnings.manage', 'hr.enabled', true],
  ['hr.insurance.read', 'hr.enabled', false], ['hr.insurance.manage', 'hr.enabled', true],
  ['hr.payroll.read', 'hr.enabled', false], ['hr.payroll.manage', 'hr.enabled', true],
  ['hr.payroll.approve', 'hr.enabled', true], ['hr.payroll.config', 'hr.enabled', true],
  ['hr.payroll.audit.read', 'hr.enabled', false], ['hr.payroll.finance.manage', 'hr.enabled', true],
  ['hr.expenses.submit', 'hr.enabled', true], ['hr.expenses.approve', 'hr.enabled', true],
  ['hr.expenses.post', 'hr.enabled', true], ['hr.expenses.config', 'hr.enabled', true], ['hr.custody.manage', 'hr.enabled', true],
  ['documents.items.read', null, false], ['documents.items.manage', null, true],
  ['documents.items.archive', null, true], ['documents.access.manage', null, true], ['documents.library.manage', null, true],
  ['pmo.projects.read', 'pmo.enabled', false], ['pmo.projects.create', 'pmo.enabled', true],
  ['pmo.projects.manage', 'pmo.enabled', true], ['pmo.finance.read', 'pmo.enabled', false], ['pmo.settings.manage', 'pmo.enabled', true],
  ['pmo.tasks.read', 'pmo.enabled', false], ['pmo.tasks.create', 'pmo.enabled', true],
  ['pmo.tasks.write', 'pmo.enabled', true], ['pmo.tasks.approve', 'pmo.enabled', true],
  ['settings.branding.manage', null, true],
  ['settings.company.read', null, false], ['settings.company.manage', null, true], ['settings.company.vat.manage', null, true], ['settings.subscription.manage', null, true],
  ['meetings.read', 'meetings.enabled', false], ['meetings.create', 'meetings.enabled', true],
  ['liwan.internal', 'chat.enabled', false],
]

describe('capability gate derivation', () => {
  it("keeps the gate of every one of today's capabilities except meetings.manage", () => {
    for (const [capability, feature, write] of TODAY) {
      expect([capability, featureForCapability(capability), isWriteCapability(capability)]).toEqual([capability, feature, write])
    }
    const listed = new Set(TODAY.map(([capability]) => capability))
    expect(KNOWN_CAPABILITIES.filter(key => !listed.has(key))).toEqual(['meetings.manage'])
  })

  it('leaves the foundation and subscription prefixes ungated by any application feature', () => {
    const locked = { platform: { readable_features: [], writable_features: [] } }
    for (const capability of ['subscription.read', 'billing.read', 'branches.manage', 'liwan.notifications', 'access.users.grant', 'settings.branding.manage', 'settings.subscription.manage']) {
      expect(featureForCapability(capability), capability).toBeNull()
      // liwan.notifications is the bell: canUse gates it on pmo/meetings, so it is only checked above.
      if (capability !== 'liwan.notifications') expect(canUse(locked, capability, true), capability).toBe(true)
    }
  })

  it('gates an area capability by its application feature and its declared sub-feature', () => {
    // The HR manifest declares these prefixes (integrator-owned); the logic is what is
    // tested here, so the map is injected instead of depending on that manifest entry.
    const subFeatures = { 'hr.recruitment.': 'hr.recruitment', 'hr.shifts.': 'hr.shifts' }
    const tenant = (readable: string[], writable: string[]) => ({
      capabilities: ['hr.recruitment.read', 'hr.recruitment.manage', 'hr.employees.read'],
      modules: ['liwan_hr'],
      entitlements: { 'hr.enabled': readable.includes('hr.enabled') },
      platform: { readable_features: readable, writable_features: writable },
    })

    expect(capabilityAllowed(
      tenant(['hr.enabled', 'hr.recruitment'], ['hr.enabled', 'hr.recruitment']),
      'hr.recruitment.read', false, subFeatures,
    )).toBe(true)
    // The application alone is not enough, and neither is the area alone.
    expect(capabilityAllowed(tenant(['hr.enabled'], ['hr.enabled']), 'hr.recruitment.read', false, subFeatures)).toBe(false)
    expect(capabilityAllowed(tenant(['hr.recruitment'], ['hr.recruitment']), 'hr.recruitment.read', false, subFeatures)).toBe(false)
    // Same read/write semantics: a read-only area keeps reads open and closes writes.
    expect(capabilityAllowed(
      tenant(['hr.enabled', 'hr.recruitment'], ['hr.enabled']), 'hr.recruitment.manage', true, subFeatures,
    )).toBe(false)
    expect(capabilityAllowed(
      tenant(['hr.enabled', 'hr.recruitment'], ['hr.enabled', 'hr.recruitment']), 'hr.recruitment.manage', true, subFeatures,
    )).toBe(true)
    // A capability outside every declared prefix keeps the application gate only.
    expect(capabilityAllowed(tenant(['hr.enabled'], ['hr.enabled']), 'hr.employees.read', false, subFeatures)).toBe(true)
  })

  it('resolves the longest declared sub-feature prefix, and none when nothing matches', () => {
    const subFeatures = { 'hr.': 'hr.enabled', 'hr.recruitment.': 'hr.recruitment' }
    expect(subFeatureForCapability('hr.recruitment.read', subFeatures)).toBe('hr.recruitment')
    expect(subFeatureForCapability('hr.recruitment.manage', subFeatures)).toBe('hr.recruitment')
    expect(subFeatureForCapability('hr.shifts.read', subFeatures)).toBe('hr.enabled')
    expect(subFeatureForCapability('pmo.tasks.read', subFeatures)).toBeNull()
    expect(subFeatureForCapability('hr.recruitment.read', {})).toBeNull()
    // A prefix that stops mid-segment matches nothing.
    expect(subFeatureForCapability('hr', { 'hr.': 'hr.enabled' })).toBeNull()
  })

  it('turns meetings.manage into a write that only a writable meetings feature opens', () => {
    expect(featureForCapability('meetings.manage')).toBe('meetings.enabled')
    expect(isWriteCapability('meetings.manage')).toBe(true)
    const readOnly = {
      capabilities: ['meetings.read', 'meetings.create', 'meetings.manage'],
      platform: { readable_features: ['meetings.enabled'], writable_features: [] },
    }
    expect(canUse(readOnly, 'meetings.read')).toBe(true)
    // series/[id].vue canAddOccurrence = can('meetings.create') && (can('meetings.manage') || organizer):
    // meetings.create was already closed on a read-only tenant, so no visible control changes.
    expect(canUse(readOnly, 'meetings.create')).toBe(false)
    expect(canUse(readOnly, 'meetings.manage')).toBe(false)
    const writable = { ...readOnly, platform: { readable_features: ['meetings.enabled'], writable_features: ['meetings.enabled'] } }
    expect(canUse(writable, 'meetings.create')).toBe(true)
    expect(canUse(writable, 'meetings.manage')).toBe(true)
  })

  it('keeps every export open to a read-only tenant, as the server serves an export as a read', () => {
    const readOnly = (feature: string) => ({ platform: { readable_features: [feature], writable_features: [] } })
    for (const [capability, feature] of [['crm.leads.export', 'crm.enabled'], ['inbox.conversations.export', 'inbox.enabled'], ['customers.export', 'customers.enabled']] as const) {
      expect(isWriteCapability(capability), capability).toBe(false)
      expect(canUse(readOnly(feature), capability), capability).toBe(true)
      expect(canUse({ platform: { readable_features: [], writable_features: [] } }, capability), capability).toBe(false)
    }
    expect(canUse(readOnly('customers.enabled'), 'customers.manage')).toBe(false)
  })

  it('gates a newer application by its own <app>.enabled feature and action', () => {
    expect(featureForCapability('sales.orders.read')).toBe('sales.enabled')
    expect(featureForCapability('sales.orders.write')).toBe('sales.enabled')
    expect(isWriteCapability('sales.orders.read')).toBe(false)
    expect(isWriteCapability('sales.orders.write')).toBe(true)
    expect(isWriteCapability('sales.reports.export')).toBe(false)
    const tenant = (readable: string[], writable: string[]) => ({
      capabilities: ['sales.orders.read', 'sales.orders.write'],
      modules: ['liwan_sales'],
      entitlements: { 'sales.enabled': readable.includes('sales.enabled') },
      platform: { readable_features: readable, writable_features: writable },
    })
    expect(canUse(tenant(['sales.enabled'], ['sales.enabled']), 'sales.orders.write')).toBe(true)
    expect(canUse(tenant(['sales.enabled'], []), 'sales.orders.read')).toBe(true)
    expect(canUse(tenant(['sales.enabled'], []), 'sales.orders.write')).toBe(false)
    expect(canUse(tenant([], []), 'sales.orders.read')).toBe(false)
    expect(canUse({ capabilities: ['sales.orders.write'] }, 'sales.orders.write')).toBe(true)
    expect(hasFeature(tenant(['sales.enabled'], []), 'sales.enabled')).toBe(true)
  })
})
