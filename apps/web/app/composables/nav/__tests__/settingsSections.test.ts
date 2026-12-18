import { describe, expect, it } from 'vitest'
import { appSettingsPages, partIsExact, settingsActiveGroup, settingsPageForPath, settingsPages, settingsPartGroup, settingsPartPath, settingsPartTarget, visibleSettingsGroups } from '../settingsSections'
import { isContextLinkActive } from '../../useShellNavigation'
import { canReachPath, requiredCapabilityForPath } from '../../../utils/accessPolicy'
import { appManifests, withManifests } from '../../../modules/manifests'
import type { AppManifest } from '../../../modules/types'

const page = (id: string) => settingsPages().find(candidate => candidate.id === id)!
const part = (pageId: string, partId: string) => page(pageId).parts.find(candidate => candidate.id === partId)!

describe('settings pages', () => {
  it('lists all core foundation pages first before the applications, in a fixed order', () => {
    expect(settingsPages().map(candidate => candidate.id)).toEqual(['company', 'team', 'system', 'integrations', 'billing', 'projects', 'meetings', 'chat', 'hr', 'finance', 'ai', 'operations', 'appointments', 'crm', 'sales', 'customers', 'products', 'inbox', 'helpdesk', 'telephony', 'inventory', 'payments'])
    expect(settingsPages().map(candidate => candidate.group)).toEqual([undefined, undefined, undefined, undefined, undefined, 'settings.sections.apps.title', 'settings.sections.apps.title', 'settings.sections.apps.title', 'settings.sections.apps.title', 'settings.sections.apps.title', 'settings.sections.apps.title', 'settings.sections.apps.title', 'settings.sections.apps.title', 'settings.sections.apps.title', 'settings.sections.apps.title', 'settings.sections.apps.title', 'settings.sections.apps.title', 'settings.sections.apps.title', 'settings.sections.apps.title', 'settings.sections.apps.title', 'settings.sections.apps.title', 'settings.sections.apps.title'])
  })
  it('hold the cards of company and system as parts of one page', () => {
    expect(page('company').to).toBe('/settings/company')
    expect(page('company').parts.map(part => part.id)).toEqual(['profile', 'address', 'contact', 'tax', 'branding'])
    expect(page('system').to).toBe('/settings/system')
    expect(page('system').icon).toBe('i-lucide-server')
    expect(page('system').parts.map(part => part.id)).toEqual(['storage', 'maintenance', 'export'])
    expect(page('integrations').to).toBe('/settings/integrations')
    expect(page('integrations').parts.map(part => [part.id, part.capability])).toEqual([['connections', 'integrations.read'], ['providers', 'integrations.manage'], ['communications', 'integrations.read']])
    expect(page('company').parts.every(part => part.to === undefined)).toBe(true)
    expect(page('team').to).toBe('/settings/team')
    expect(page('team').parts.map(part => part.within)).toEqual(['/settings/team/users', '/settings/team/roles', '/settings/team/branches', undefined, '/settings/team/access-log'])
  })
  it('registers the storage page as a company-administration system part', () => {
    const path = '/settings/system/storage'
    expect(settingsPageForPath(path)?.id).toBe('system')
    expect(settingsPartPath(page('system'), part('system', 'storage'))).toBe(path)
    const maintenanceManager = { capabilities: ['settings.maintenance.manage'] }
    expect(canReachPath(maintenanceManager, '/settings/system')).toBe(true)
    expect(canReachPath(maintenanceManager, path)).toBe(false)
    expect(canReachPath({ capabilities: ['settings.company.read'] }, path)).toBe(false)
    expect(canReachPath({ capabilities: ['settings.company.manage'] }, path)).toBe(true)
  })
  it('gates the maintenance booking routes on exactly the maintenance part capability, never failing open', () => {
    for (const path of ['/settings/system/maintenance/new', '/settings/system/maintenance/3/edit']) {
      expect(requiredCapabilityForPath(path)).toBe('settings.maintenance.manage')
      expect(canReachPath({ capabilities: ['settings.maintenance.manage'] }, path)).toBe(true)
      expect(canReachPath({ capabilities: [] }, path)).toBe(false)
      expect(canReachPath({ capabilities: ['settings.company.manage'] }, path)).toBe(false)
      expect(canReachPath({ capabilities: ['tenant.export'] }, path)).toBe(false)
    }
    expect(settingsPageForPath('/settings/system/maintenance/3/edit')?.id).toBe('system')
  })
  it('keep billing as pages of their own', () => {
    expect(page('billing').parts.map(part => part.to)).toEqual(['/subscription', '/subscription/change', '/subscription/status', '/subscription/branches', '/subscription/invoices'])
  })
  it('build one page per application from the registered manifests', () => {
    const apps = () => appSettingsPages().map(candidate => candidate.to)
    expect(apps()).toEqual(['/settings/apps/projects', '/settings/apps/meetings', '/settings/apps/chat', '/settings/apps/hr', '/settings/apps/finance', '/settings/apps/ai', '/settings/apps/operations/processes', '/settings/apps/appointments', '/settings/apps/crm', '/settings/apps/sales', '/settings/apps/customers', '/settings/apps/products', '/settings/apps/inbox', '/settings/apps/helpdesk', '/settings/apps/telephony', '/settings/apps/inventory', '/settings/apps/payments'])
    expect(page('payments').parts.map(part => [part.id, part.capability])).toEqual([['providers', 'payments.providers.manage'], ['orders', 'payments.settings.manage']])
    expect(page('meetings').parts.map(part => [part.id, part.capability])).toEqual([['schedule', 'meetings.settings.manage']])
    expect(page('chat').parts.map(part => [part.id, part.capability])).toEqual([['messages', 'chat.settings.manage']])
    expect(page('hr').parts.map(part => [part.id, part.capability])).toEqual([['leave', 'hr.leave.config'], ['payroll', 'hr.payroll.read'], ['audit', 'hr.payroll.audit.read'], ['shifts', 'hr.shifts.manage'], ['warnings', 'hr.warnings.manage'], ['insurance', 'hr.insurance.manage'], ['expenses', 'hr.expenses.config'], ['branch-access', 'hr.employees.manage']])
    expect(page('projects').parts.map(part => part.id)).toEqual(['project-creation', 'project-defaults', 'project-tools', 'project-approval', 'project-finance', 'project-change-categories', 'project-reminders', 'project-extensions', 'catalogs'])
    expect(page('projects').groups).toEqual([
      { id: 'basics', labelKey: 'settings.projects.groups.basics', parts: ['project-creation', 'project-defaults'] },
      { id: 'governance', labelKey: 'settings.projects.groups.governance', parts: ['project-tools', 'project-approval', 'project-finance', 'project-change-categories'] },
      { id: 'reminders', labelKey: 'settings.projects.groups.reminders', parts: ['project-reminders', 'project-extensions', 'catalogs'] },
    ])
    expect(page('finance').parts.map(part => [part.id, part.to, part.within])).toEqual([['setup', undefined, undefined], ['modules', undefined, undefined], ['approvals', undefined, undefined], ['presets', undefined, undefined], ['currency', undefined, undefined], ['currencies', '/settings/apps/finance/currencies', undefined], ['accounts', '/settings/apps/finance/accounts', undefined], ['journals', '/settings/apps/finance/journals', undefined], ['taxes', '/settings/apps/finance/taxes', undefined], ['fiscal-positions', '/settings/apps/finance/fiscal-positions', undefined], ['payment-terms', '/settings/apps/finance/payment-terms', undefined], ['asset-profiles', '/settings/apps/finance/asset-profiles', undefined], ['reconcile-models', '/settings/apps/finance/reconcile-models', undefined], ['analytic', undefined, undefined], ['credit-limits', undefined, undefined], ['closing', undefined, undefined], ['zatca', undefined, undefined], ['audit', undefined, '/settings/apps/finance/audit']])
    const pilot: AppManifest = {
      id: 'pilot', feature: 'pilot.enabled', routePrefixes: ['/pilot'], rail: [{ id: 'pilot', labelKey: 'nav.pilot', icon: 'i-lucide-handshake', to: '/pilot', order: 90 }], nav: [],
      settings: { id: 'pilot', labelKey: 'nav.pilot', icon: 'i-lucide-handshake', to: '/settings/apps/pilot', parts: [{ id: 'pipeline', labelKey: 'pilot.settings', icon: 'i-lucide-handshake', capability: 'pilot.settings.manage' }] },
    }
    withManifests([...appManifests, pilot], () => expect(apps()).toContain('/settings/apps/pilot'))
  })
  it('own the paths beneath them, the subscription pages included', () => {
    expect(settingsPageForPath('/settings')).toBeNull()
    expect(settingsPageForPath('/settings/company#branding')?.id).toBe('company')
    expect(settingsPageForPath('/settings/team/users/3?x=1')?.id).toBe('team')
    expect(settingsPageForPath('/settings/apps/projects/catalogs/types')?.id).toBe('projects')
    expect(settingsPageForPath('/settings/apps/finance/audit')?.id).toBe('finance')
    expect(settingsPageForPath('/settings/apps/hr')?.id).toBe('hr')
    expect(settingsPageForPath('/subscription/invoices/4')?.id).toBe('billing')
    expect(settingsPageForPath('/settings/teams')).toBeNull()
  })
  it('send a card to its page with the id as hash, and a part with its own page to that page', () => {
    expect(settingsPartTarget(page('company'), page('company').parts[4]!)).toEqual({ path: '/settings/company', hash: '#branding' })
    expect(settingsPartTarget(page('team'), page('team').parts[1]!)).toEqual({ path: '/settings/team', hash: '#roles' })
    expect(settingsPartTarget(page('billing'), page('billing').parts[1]!)).toBe('/subscription/change')
    expect(settingsPartPath(page('company'), page('company').parts[4]!)).toBe('/settings/company#branding')
    expect(settingsPartPath(page('team'), page('team').parts[0]!)).toBe('/settings/team/users')
    expect(settingsPartPath(page('company'), page('company').parts[4]!)).toBe('/settings/company#branding')
    expect(settingsPartPath(page('company'), { ...page('company').parts[0]!, within: '/settings/company/all' })).toBe('/settings/company/all')
  })
  it('opens a grouped part on its tab, and leaves an ungrouped part above the tabs', () => {
    expect(settingsPartGroup(page('crm'), 'terms')).toBe('basics')
    expect(settingsPartGroup(page('crm'), 'sources')).toBe('workflow')
    expect(settingsPartGroup(page('crm'), 'privacy')).toBe('privacy')
    expect(settingsPartGroup(page('crm'), 'preset')).toBeUndefined()
    expect(settingsPartGroup(page('company'), 'profile')).toBeUndefined()
    expect(settingsPartTarget(page('crm'), part('crm', 'terms'))).toEqual({ path: '/settings/apps/crm', query: { tab: 'basics' }, hash: '#terms' })
    expect(settingsPartTarget(page('crm'), part('crm', 'preset'))).toEqual({ path: '/settings/apps/crm', hash: '#preset' })
    expect(settingsPartPath(page('crm'), part('crm', 'terms'))).toBe('/settings/apps/crm?tab=basics#terms')
    expect(settingsPartPath(page('crm'), part('crm', 'preset'))).toBe('/settings/apps/crm#preset')
    expect(settingsPartPath(page('projects'), part('projects', 'project-tools'))).toBe('/settings/apps/projects?tab=governance#project-tools')
    // A part with its own page or full list keeps its own target, whatever its group.
    expect(settingsPartPath(page('crm'), { ...part('crm', 'terms'), to: '/settings/apps/crm/terms' })).toBe('/settings/apps/crm/terms')
    expect(settingsPartTarget(page('crm'), { ...part('crm', 'terms'), to: '/settings/apps/crm/terms' })).toBe('/settings/apps/crm/terms')
  })
  it('keeps only the groups that keep a visible part', () => {
    const groups = [{ id: 'one', labelKey: 'one', parts: ['a', 'b'] }, { id: 'two', labelKey: 'two', parts: ['c'] }]
    expect(visibleSettingsGroups(groups, ['a', 'c'])).toEqual([{ id: 'one', labelKey: 'one', parts: ['a'] }, { id: 'two', labelKey: 'two', parts: ['c'] }])
    expect(visibleSettingsGroups(groups, ['b'])).toEqual([{ id: 'one', labelKey: 'one', parts: ['b'] }])
    expect(visibleSettingsGroups(groups, ['x'])).toEqual([])
    expect(visibleSettingsGroups(undefined, ['a'])).toEqual([])
  })
  it('picks the tab from the hash, else the query, else the first visible group', () => {
    const groups = [{ id: 'one', labelKey: 'one', parts: ['a', 'b'] }, { id: 'two', labelKey: 'two', parts: ['c'] }]
    expect(settingsActiveGroup(groups, '#c', 'one')).toBe('two')
    expect(settingsActiveGroup(groups, '#c', undefined)).toBe('two')
    expect(settingsActiveGroup(groups, '', 'two')).toBe('two')
    expect(settingsActiveGroup(groups, '#zzz', 'zzz')).toBe('one')
    expect(settingsActiveGroup(groups, '', undefined)).toBe('one')
    expect(settingsActiveGroup([], '', 'one')).toBeNull()
  })
  it('keeps a part with sibling pages beneath it from matching them', () => {
    const [pack, change] = page('billing').parts
    expect(partIsExact(pack!, [pack!, change!])).toBe(true)
    expect(partIsExact(change!, [pack!, change!])).toBe(false)
    expect(partIsExact(page('company').parts[0]!, page('company').parts)).toBe(false)
  })
  it('mark links active by prefix, by their own exact path, by the shared rule or by the card being read', () => {
    expect(isContextLinkActive('/settings/team/roles', { to: '/settings/team/users', within: '/settings/team' })).toBe(true)
    expect(isContextLinkActive('/settings/company', { to: '/settings/team/users', within: '/settings/team' })).toBe(false)
    expect(isContextLinkActive('/subscription/status', { to: '/subscription', exact: true })).toBe(false)
    expect(isContextLinkActive('/subscription/', { to: '/subscription', exact: true })).toBe(true)
    expect(isContextLinkActive('/settings/team/users', { to: '/settings', exact: true })).toBe(false)
    expect(isContextLinkActive('/settings/team/users/3', { to: '/settings/team/users' })).toBe(true)
    const contact = { path: '/settings/company', hash: '#contact' }
    expect(isContextLinkActive('/settings/company', { to: contact }, 'contact')).toBe(true)
    expect(isContextLinkActive('/settings/company', { to: contact }, 'branding')).toBe(false)
    expect(isContextLinkActive('/settings/system', { to: contact }, 'contact')).toBe(false)
    // A card with a full list page stays lit there too.
    const audit = { to: { path: '/settings/apps/finance', hash: '#audit' }, within: '/settings/apps/finance/audit' }
    expect(isContextLinkActive('/settings/apps/finance/audit', audit, 'setup')).toBe(true)
    expect(isContextLinkActive('/settings/apps/finance', audit, 'setup')).toBe(false)
  })
})
