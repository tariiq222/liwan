import { describe, expect, it } from 'vitest'
import { attentionProviders } from '../../surfaces'
import { applicationNavigation } from '../../../composables/nav/applicationNavigation'
import { visibleProviders } from '../../../composables/nav/attentionModel'
import { personalAction, personalEntries } from '../../../composables/nav/personalModel'
import { contextLinksForModule, useNav, visibleSettingsPages } from '../../../composables/nav/shellModules'
import { visibleSettingsGroups } from '../../../composables/nav/settingsSections'
import { canReach, canReachPath, planDenialCode } from '../../../utils/accessPolicy'
import { hrSettingsTextKeys } from '../settingsTabs'

// Leave is a module of HR: without `hr.leave` nothing about it is offered, and the rest of HR is unchanged.
const CAPABILITIES = ['liwan.internal', 'hr.employees.read', 'hr.leave.read', 'hr.leave.request', 'hr.leave.approve', 'hr.leave.manage', 'hr.leave.config', 'hr.shifts.read']
const identity = (...features: string[]) => {
  const readable = ['hr.enabled', ...features]
  return { capabilities: CAPABILITIES, platform: { readable_features: readable, writable_features: readable } }
}
const off = identity('hr.shifts')
const on = identity('hr.leave', 'hr.shifts')
const LEAVE_PATHS = ['/hr/leave', '/hr/leave/7', '/hr/leave/allocations', '/hr/leave/allocations/new', '/account/leave', '/account/leave/new', '/account/leave/7', '/settings/apps/hr/leave-approval/edit']
const linkIds = (actor: ReturnType<typeof identity>, path: string) => contextLinksForModule('hr', actor, path).map(link => link.id)
const settingsParts = (actor: ReturnType<typeof identity>) => visibleSettingsPages(actor).find(({ page }) => page.id === 'hr')?.parts.map(part => part.id) ?? []
const personalPaths = (actor: ReturnType<typeof identity>) => personalEntries(actor).map(entry => entry.to)

describe('the leave module', () => {
  it('locks every leave page for the plan, and opens them when on', () => {
    for (const path of LEAVE_PATHS) {
      expect(canReachPath(off, path), path).toBe(false)
      expect(planDenialCode(off, path), path).toBe('feature_not_included')
      expect(canReachPath(on, path), path).toBe(true)
    }
  })

  it('offers no leave entry, settings card or attention query when off', () => {
    expect(useNav(off).map(item => item.to)).not.toContain('/hr/leave')
    expect(linkIds(off, '/hr/shifts')).not.toContain('leave')
    expect(settingsParts(off)).not.toContain('leave')
    expect(personalPaths(off)).not.toContain('/account/leave')
    expect(canReach(off, 'hr.leave.request', '/account/leave/new')).toBe(false)
    expect(visibleProviders(attentionProviders(), capability => canReach(off, capability)).map(provider => provider.id)).not.toContain('hr-leave-approvals')
  })

  it('offers them when on', () => {
    expect(useNav(on).map(item => item.to)).toContain('/hr/leave')
    expect(linkIds(on, '/hr/shifts')).toContain('leave')
    expect(settingsParts(on)).toContain('leave')
    expect(personalPaths(on)).toContain('/account/leave')
    const entry = personalEntries(on).find(item => item.to === '/account/leave')!
    expect(personalAction(entry, on)?.to).toBe('/account/leave/new')
    expect(visibleProviders(attentionProviders(), capability => canReach(on, capability)).map(provider => provider.id)).toContain('hr-leave-approvals')
  })

  it.each([[off, '/hr/shifts'], [on, '/hr/leave']])('keeps the time section in the sidebar, opening on a module that is on (%#)', (actor, target) => {
    for (const path of ['/hr', '/hr/shifts']) {
      const contextLinks = contextLinksForModule('hr', actor, path)
      const menu = applicationNavigation({ identity: actor, route: { path, fullPath: path, query: {}, params: {} }, activeId: 'hr', contextLinks, translate: key => key })
      const rows = menu.find(item => item.id === 'hr')!.sections.flatMap(section => section.items)
      expect(rows.find(row => row.label === 'hr.nav.time')?.to, path).toBe(target)
    }
  })

  it('drops the time section when leave and shifts are both off', () => {
    const none = identity()
    const menu = applicationNavigation({ identity: none, route: { path: '/hr', fullPath: '/hr', query: {}, params: {} }, activeId: 'hr', contextLinks: contextLinksForModule('hr', none, '/hr'), translate: key => key })
    const rows = menu.find(item => item.id === 'hr')!.sections.flatMap(section => section.items)
    expect(rows.map(row => row.label)).not.toContain('hr.nav.time')
  })
})

describe('the leave and shifts settings tab and neutral HR description', () => {
  const manager = (...features: string[]) => ({ ...identity(...features), capabilities: [...CAPABILITIES, 'hr.shifts.manage'] })
  const tabParts = (actor: ReturnType<typeof identity>) => {
    const visible = visibleSettingsPages(actor).find(entry => entry.page.id === 'hr')
    if (!visible) return undefined
    return visibleSettingsGroups(visible.page.groups, visible.parts.map(part => part.id)).find(group => group.id === 'leave')?.parts
  }

  it('keeps the full domain description and default time tab when all four named modules are open', () => {
    const full = manager('hr.leave', 'hr.shifts', 'hr.payroll', 'hr.insurance')
    expect(hrSettingsTextKeys(full)).toBeNull()
    expect(tabParts(full)).toEqual(['leave', 'shifts'])
  })

  it.each([
    [['hr.leave', 'hr.shifts', 'hr.insurance'], { description: 'settings.domains.hr.descriptionNeutral' }, ['leave', 'shifts']],
    [['hr.leave', 'hr.shifts', 'hr.payroll'], { description: 'settings.domains.hr.descriptionNeutral' }, ['leave', 'shifts']],
    [['hr.shifts', 'hr.payroll', 'hr.insurance'], { description: 'settings.domains.hr.descriptionNeutral', timeTab: 'settings.domains.hr.tabs.shiftsOnly' }, ['shifts']],
    [['hr.leave', 'hr.payroll', 'hr.insurance'], { description: 'settings.domains.hr.descriptionNeutral', timeTab: 'settings.domains.hr.tabs.leaveOnly' }, ['leave']],
    [['hr.shifts'], { description: 'settings.domains.hr.descriptionNeutral', timeTab: 'settings.domains.hr.tabs.shiftsOnly' }, ['shifts']],
    [['hr.leave'], { description: 'settings.domains.hr.descriptionNeutral', timeTab: 'settings.domains.hr.tabs.leaveOnly' }, ['leave']],
  ])('uses the neutral description when any of the four modules is missing and keeps the time tab rule (%j)', (features, keys, parts) => {
    expect(hrSettingsTextKeys(manager(...features))).toEqual(keys)
    expect(tabParts(manager(...features))).toEqual(parts)
  })

  it('leaves the time settings group hidden without any visible part', () => {
    expect(hrSettingsTextKeys(manager())).toEqual({ description: 'settings.domains.hr.descriptionNeutral' })
    expect(visibleSettingsPages(manager()).find(entry => entry.page.id === 'hr')).toBeUndefined()
    expect(tabParts(manager())).toBeUndefined()
  })

  it.each([
    [[], ['work-week']],
    [['hr.leave'], ['work-week', 'leave']],
    [['hr.shifts'], ['work-week', 'shifts']],
    [['hr.leave', 'hr.shifts'], ['work-week', 'leave', 'shifts']],
    [['hr.leave', 'hr.shifts', 'hr.payroll', 'hr.insurance'], ['work-week', 'leave', 'shifts']],
  ])('uses a neutral time tab for managers with work week and the visible modules (%j)', (features, parts) => {
    const actor = { ...manager(...features), capabilities: [...CAPABILITIES, 'hr.shifts.manage', 'hr.employees.manage'] }
    expect(hrSettingsTextKeys(actor)).toEqual({
      description: features.length === 4 ? 'settings.domains.hr.description' : 'settings.domains.hr.descriptionNeutral',
      timeTab: 'hr.workWeek.timeTab',
    })
    expect(tabParts(actor)).toEqual(parts)
  })

  it('keeps module-only labels when the work-week setting is not accessible', () => {
    const readonly = { ...manager('hr.leave'), capabilities: [...CAPABILITIES, 'hr.employees.manage'], platform: { readable_features: ['hr.enabled', 'hr.leave'], writable_features: [] } }
    expect(hrSettingsTextKeys(readonly)).toEqual({ description: 'settings.domains.hr.descriptionNeutral', timeTab: 'settings.domains.hr.tabs.leaveOnly' })
  })

})
