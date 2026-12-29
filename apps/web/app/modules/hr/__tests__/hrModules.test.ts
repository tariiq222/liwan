import { describe, expect, it } from 'vitest'
import { attentionProviders } from '../../surfaces'
import { visibleProviders } from '../../../composables/nav/attentionModel'
import { personalAction, personalEntries } from '../../../composables/nav/personalModel'
import { contextLinksForModule, useNav, visibleSettingsPages } from '../../../composables/nav/shellModules'
import { visibleSettingsGroups } from '../../../composables/nav/settingsSections'
import { canReach, canReachPath, planDenialCode } from '../../../utils/accessPolicy'
import { hrSettingsTextKeys } from '../settingsTabs'

const CAPABILITIES = ['liwan.internal', 'hr.employees.read', 'hr.employees.manage', 'hr.leave.read', 'hr.leave.request', 'hr.leave.approve', 'hr.leave.manage', 'hr.leave.config', 'hr.shifts.read', 'hr.shifts.manage']
const identity = (features: string[] = [], capabilities = CAPABILITIES) => {
  const enabled = ['hr.enabled', ...features]
  return { capabilities, platform: { readable_features: enabled, writable_features: enabled } }
}
const parts = (actor: ReturnType<typeof identity>) => visibleSettingsPages(actor).find(({ page }) => page.id === 'hr')
const LEAVE_PATHS = ['/hr/leave', '/hr/leave/7', '/hr/leave/allocations', '/hr/leave/allocations/new', '/account/leave', '/account/leave/new', '/account/leave/7', '/settings/apps/hr/leave-approval/edit']
const MODULES = [
  ['hr.payroll', '/hr/payroll', 'hr.payroll.read'],
  ['hr.shifts', '/hr/shifts', 'hr.shifts.read'],
  ['hr.warnings', '/hr/warnings', 'hr.warnings.read'],
  ['hr.expenses', '/hr/expenses', 'hr.expenses.submit'],
  ['hr.assets', '/hr/assets', 'hr.assets.read'],
  ['hr.recruitment', '/hr/recruitment', 'hr.recruitment.read'],
  ['hr.onboarding', '/hr/onboarding', 'hr.onboarding.read'],
  ['hr.offboarding', '/hr/offboarding', 'hr.offboarding.read'],
  ['hr.insurance', '/hr/insurance', 'hr.insurance.read'],
] as const

describe('HR base and independent modules', () => {
  it('opens leave routes, navigation, self-service, settings and attention with the base alone', () => {
    const actor = identity()
    for (const path of LEAVE_PATHS) {
      expect(canReachPath(actor, path), path).toBe(true)
      expect(planDenialCode(actor, path), path).toBeNull()
    }
    expect(useNav(actor).map(item => item.to)).toContain('/hr/leave')
    expect(contextLinksForModule('hr', actor, '/hr/leave').map(link => link.id)).toContain('leave')
    expect(parts(actor)?.parts.map(part => part.id)).toEqual(['work-week', 'leave', 'branch-access'])
    const entry = personalEntries(actor).find(item => item.to === '/account/leave')!
    expect(personalAction(entry, actor)?.to).toBe('/account/leave/new')
    expect(visibleProviders(attentionProviders(), capability => canReach(actor, capability)).map(provider => provider.id)).toContain('hr-leave-approvals')
  })

  it.each(MODULES)('opens %s alone while retaining leave and closing the other modules', (feature, path, capability) => {
    const capabilities = [...CAPABILITIES, ...MODULES.map(row => row[2])]
    const actor = identity([feature], capabilities)
    expect(canReachPath(actor, path)).toBe(true)
    expect(canReachPath(actor, '/account/leave/new')).toBe(true)
    for (const [other, otherPath] of MODULES) {
      if (other !== feature) expect(canReachPath(actor, otherPath), otherPath).toBe(false)
    }
    expect(canReachPath(identity([feature], []), path), capability).toBe(false)
  })

  it('removes shifts and expenses when disabled without removing base leave or work week', () => {
    const actor = identity([], [...CAPABILITIES, 'hr.expenses.submit', 'hr.custody.manage'])
    for (const path of ['/hr/shifts', '/account/schedule', '/hr/expenses', '/hr/custody', '/hr/custody/new']) {
      expect(canReachPath(actor, path), path).toBe(false)
      expect(planDenialCode(actor, path), path).toBe('feature_not_included')
    }
    expect(useNav(actor).map(item => item.to)).not.toContain('/hr/custody')
    const settings = parts(actor)!
    expect(visibleSettingsGroups(settings.page.groups, settings.parts.map(part => part.id)).find(group => group.id === 'leave')?.parts).toEqual(['work-week', 'leave'])
  })

  it('closes every leave route when HR is disabled despite the employee permissions', () => {
    const disabled = { ...identity(), platform: { readable_features: [], writable_features: [] } }
    for (const path of LEAVE_PATHS) {
      expect(canReachPath(disabled, path), path).toBe(false)
      expect(planDenialCode(disabled, path), path).toBe('feature_not_included')
    }
  })

  it('retains capability denials and read-only writes for base leave', () => {
    expect(canReachPath(identity([], ['hr.employees.read']), '/hr/leave')).toBe(false)
    expect(canReachPath(identity([], ['hr.leave.read']), '/account/leave')).toBe(false)
    expect(parts(identity([], ['hr.leave.config']))?.parts.map(part => part.id)).toEqual(['leave'])
    expect(parts(identity([], ['hr.employees.read']))).toBeUndefined()
    const reader = { ...identity(), platform: { readable_features: ['hr.enabled'], writable_features: [], read_only: true } }
    expect(canReachPath(reader, '/account/leave')).toBe(true)
    expect(canReachPath(reader, '/account/leave/new')).toBe(false)
    expect(planDenialCode(reader, '/account/leave/new')).toBe('tenant_read_only')
  })

  it('uses the general time tab with base leave and work week, and describes only available modules', () => {
    expect(parts(identity())?.page.groups?.find(group => group.id === 'leave')?.labelKey).toBe('hr.workWeek.timeTab')
    expect(hrSettingsTextKeys(identity())).toEqual({ description: 'settings.domains.hr.descriptionNeutral' })
    expect(hrSettingsTextKeys(identity(['hr.shifts', 'hr.payroll', 'hr.insurance']))).toBeNull()
  })
})
