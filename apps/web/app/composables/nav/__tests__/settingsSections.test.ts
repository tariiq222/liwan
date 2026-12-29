import { describe, expect, it } from 'vitest'
import {
  appSettingsPages,
  partIsExact,
  resolveDomainLabelKey,
  settingsActiveGroup,
  settingsDomainForPage,
  settingsDomainForPath,
  settingsDomains,
  settingsPageForPath,
  settingsPages,
  settingsPartGroup,
  settingsPartPath,
  settingsPartTarget,
  visibleSettingsGroups,
} from '../settingsSections'
import { isContextLinkActive } from '../../useShellNavigation'
import { canReachPath, firstAllowedPath, requiredCapabilityForPath } from '../../../utils/accessPolicy'
import { appManifests, withManifests } from '../../../modules/manifests'
import type { AppManifest } from '../../../modules/types'

const page = (id: string) => settingsPages().find(candidate => candidate.id === id)!
const part = (pageId: string, partId: string) => page(pageId).parts.find(candidate => candidate.id === partId)!

describe('settings pages', () => {
  it('lists all core foundation pages first before the applications, in a fixed order', () => {
    expect(settingsPages().map(candidate => candidate.id)).toEqual([
      'company', 'team', 'messaging', 'integrations', 'system', 'billing',
      'projects', 'meetings', 'chat', 'hr', 'finance', 'ai', 'operations', 'appointments',
      'crm', 'sales', 'customers', 'products', 'inbox', 'helpdesk', 'telephony', 'inventory', 'purchase', 'subscriptions', 'healthcare', 'payments',
    ])
    expect(settingsPages().map(candidate => candidate.group)).toEqual([
      undefined, undefined, undefined, undefined, undefined, undefined,
      ...Array(20).fill('settings.sections.apps.title'),
    ])
  })

  it('defines the 15 mental domains (6 platform + 9 apps) in fixed order and supports ad-hoc manifests', () => {
    const domains = settingsDomains()
    expect(domains.map(d => [d.id, d.group, d.tint])).toEqual([
      ['company', 'platform', 'ink'],
      ['team', 'platform', 'indigo'],
      ['messaging', 'platform', 'emerald'],
      ['integrations', 'platform', 'amber'],
      ['system', 'platform', 'ink'],
      ['billing', 'platform', 'sky'],
      ['finance', 'apps', 'emerald'],
      ['hr', 'apps', 'coral'],
      ['sales-customers', 'apps', 'blue'],
      ['customer-support', 'apps', 'teal'],
      ['telephony-appointments', 'apps', 'violet'],
      ['inventory-purchase', 'apps', 'amber'],
      ['work-projects', 'apps', 'indigo'],
      ['healthcare', 'apps', 'teal'],
      ['ai', 'apps', 'ink'],
    ])
    expect(settingsDomainForPage('chat')?.id).toBe('messaging')
    expect(settingsDomainForPage('payments')?.id).toBe('integrations')
    expect(settingsDomainForPage('subscriptions')?.id).toBe('sales-customers')
    expect(settingsDomainForPage('helpdesk')?.id).toBe('customer-support')
    expect(settingsDomainForPage('appointments')?.id).toBe('telephony-appointments')
    expect(settingsDomainForPage('purchase')?.id).toBe('inventory-purchase')
    expect(settingsDomainForPage('meetings')?.id).toBe('work-projects')
    expect(settingsDomainForPage('unknown')).toBeNull()

    const pilot: AppManifest = {
      id: 'pilot', feature: 'pilot.enabled', routePrefixes: ['/pilot'], rail: [{ id: 'pilot', labelKey: 'nav.pilot', icon: 'i-lucide-handshake', to: '/pilot', order: 90 }], nav: [],
      settings: { id: 'pilot', labelKey: 'nav.pilot', icon: 'i-lucide-handshake', to: '/settings/apps/pilot', parts: [{ id: 'pipeline', labelKey: 'pilot.settings', icon: 'i-lucide-handshake', capability: 'pilot.settings.manage' }] },
    }
    withManifests([...appManifests, pilot], () => {
      expect(settingsDomains().map(d => d.id)).toContain('pilot')
      expect(settingsDomainForPage('pilot')).toMatchObject({ id: 'pilot', group: 'apps', labelKey: 'nav.pilot', tint: 'ink', pageIds: ['pilot'] })
    })
  })

  it('resolves dynamic single-app titles for multi-app paired domains only', () => {
    const salesDomain = settingsDomains().find(d => d.id === 'sales-customers')!
    const messagingDomain = settingsDomains().find(d => d.id === 'messaging')!
    const financeDomain = settingsDomains().find(d => d.id === 'finance')!
    expect(resolveDomainLabelKey(salesDomain, [page('crm')])).toBe('nav.crm')
    expect(resolveDomainLabelKey(salesDomain, [page('sales')])).toBe('sales.title')
    expect(resolveDomainLabelKey(salesDomain, [page('crm'), page('sales')])).toBe('settings.domains.sales-customers.title')
    // Platform domains always keep their platform title even with one visible page.
    expect(resolveDomainLabelKey(messagingDomain, [page('messaging')])).toBe('settings.domains.messaging.title')
    expect(resolveDomainLabelKey(financeDomain, [page('finance')])).toBe('settings.domains.finance.title')
  })

  it('holds the cards and tab groups of company, team, messaging, integrations and system cleanly', () => {
    expect(page('company').to).toBe('/settings/company')
    expect(page('company').parts.map(p => p.id)).toEqual(['profile', 'address', 'contact', 'tax', 'branding'])
    expect(page('company').groups?.map(g => g.id)).toEqual(['identity', 'settings'])
    expect(page('company').parts.every(p => p.to === undefined)).toBe(true)

    expect(page('team').to).toBe('/settings/team')
    expect(page('team').parts.map(p => p.within)).toEqual(['/settings/team/users', '/settings/team/roles', '/settings/team/branches', undefined, undefined, '/settings/team/access-log'])
    expect(page('team').groups?.map(g => g.id)).toEqual(['people', 'branches', 'settings'])

    expect(page('messaging').to).toBe('/settings/messaging')
    expect(page('messaging').parts.map(p => [p.id, p.capability, p.saasOnly ?? false])).toEqual([
      ['reminders', 'finance.setup.read', false],
      ['templates', 'mail.templates.manage', false],
      ['mail', 'mail.domain.manage', true],
      ['communications', 'integrations.read', false],
      ['messaging-general', 'chat.settings.manage', false],
    ])
    expect(page('messaging').groups?.map(g => [g.id, g.parts])).toEqual([
      ['reminders', ['reminders', 'templates']],
      ['channels', ['mail', 'communications']],
      ['settings', ['messaging-general']],
    ])
    expect(settingsPartPath(page('messaging'), part('messaging', 'templates'))).toBe('/settings/messaging?tab=reminders#templates')

    expect(page('integrations').to).toBe('/settings/integrations')
    expect(page('integrations').parts.map(p => [p.id, p.capability])).toEqual([
      ['connections', 'integrations.read'],
      ['keys', 'integrations.read'],
      ['endpoints', 'integrations.read'],
      ['deliveries', 'integrations.log.read'],
      ['providers', 'integrations.manage'],
    ])
    // Communications moved cleanly into messaging so no duplicate path exists.
    expect(page('integrations').parts.some(p => p.id === 'communications')).toBe(false)

    expect(page('system').to).toBe('/settings/system')
    expect(page('system').icon).toBe('i-lucide-server')
    expect(page('system').parts.map(p => p.id)).toEqual(['storage', 'maintenance', 'export', 'audit'])
    expect(page('system').groups?.map(g => g.id)).toEqual(['storage', 'audit', 'settings'])
    expect(settingsPartPath(page('system'), part('system', 'audit'))).toBe('/settings/system?tab=audit#audit')
  })

  it('prefers the longest matching prefix so /settings/integrations/communications resolves to messaging', () => {
    expect(settingsPageForPath('/settings/integrations/communications')?.id).toBe('messaging')
    expect(settingsPageForPath('/settings/integrations/communications/senders/new')?.id).toBe('messaging')
    expect(settingsDomainForPath('/settings/integrations/communications')?.id).toBe('messaging')
    expect(settingsPageForPath('/settings/messaging/templates')?.id).toBe('messaging')
    expect(settingsPageForPath('/settings/messaging/templates/finance.payment_reminder')?.id).toBe('messaging')
    expect(settingsDomainForPath('/settings/messaging/templates/finance.payment_reminder')?.id).toBe('messaging')
    expect(settingsPageForPath('/settings/integrations')?.id).toBe('integrations')
    expect(settingsPageForPath('/settings/integrations/connections/1')?.id).toBe('integrations')
    expect(settingsDomainForPath('/settings/integrations/connections/1')?.id).toBe('integrations')
    expect(settingsDomainForPath('/settings/apps/payments')?.id).toBe('integrations')
    expect(settingsDomainForPath('/settings/apps/chat')?.id).toBe('messaging')
    expect(settingsDomainForPath('/settings/apps/sales')?.id).toBe('sales-customers')
    expect(settingsDomainForPath('/settings')).toBeNull()
  })

  it('gates /settings/messaging by visible part capabilities and keeps /settings/integrations/communications on integrations.read', () => {
    expect(requiredCapabilityForPath('/settings/integrations/communications')).toBe('integrations.read')
    expect(requiredCapabilityForPath('/settings/integrations/communications/senders/new')).toBe('integrations.manage')
    expect(canReachPath({ capabilities: ['settings.company.read'] }, '/settings/integrations/communications')).toBe(false)
    expect(canReachPath({ capabilities: ['integrations.read'] }, '/settings/integrations/communications')).toBe(true)
    expect(canReachPath({ capabilities: ['integrations.read'] }, '/settings/integrations/communications/senders/new')).toBe(false)
    expect(canReachPath({ capabilities: ['integrations.manage'] }, '/settings/integrations/communications/senders/new')).toBe(true)

    expect(canReachPath({ capabilities: [] }, '/settings/messaging')).toBe(false)
    expect(canReachPath({ capabilities: ['pmo.tasks.read'] }, '/settings/messaging')).toBe(false)
    // settings.company.read and inbox.settings.manage alone never open /settings/messaging.
    expect(canReachPath({ capabilities: ['settings.company.read'] }, '/settings/messaging')).toBe(false)
    expect(canReachPath({ capabilities: ['inbox.settings.manage'] }, '/settings/messaging')).toBe(false)
    for (const cap of [
      'mail.templates.manage',
      'integrations.read',
      'chat.settings.manage',
      'finance.setup.read',
      'pmo.settings.manage',
      'subscriptions.settings.manage',
      'appointments.bookings.manage',
      'inbox.automation.manage',
    ]) {
      expect(canReachPath({ capabilities: [cap] }, '/settings/messaging'), cap).toBe(true)
    }

    // Message template routes require mail.templates.manage in both SaaS and non_saas deployments (R8).
    for (const templatePath of ['/settings/messaging/templates', '/settings/messaging/templates/finance.payment_reminder']) {
      expect(requiredCapabilityForPath(templatePath), templatePath).toBe('mail.templates.manage')
      expect(canReachPath({ capabilities: ['mail.templates.manage'] }, templatePath), templatePath).toBe(true)
      expect(canReachPath({ capabilities: ['integrations.read'] }, templatePath), templatePath).toBe(false)
      expect(canReachPath({ capabilities: ['finance.setup.read'] }, templatePath), templatePath).toBe(false)
    }

    // R8: mail.domain.manage only opens /settings/messaging in SaaS builds.
    expect(canReachPath({ capabilities: ['mail.domain.manage'] }, '/settings/messaging')).toBe(false)
    expect(canReachPath({ capabilities: ['mail.domain.manage'], customerCommercialEnabled: true, commercial: { mode: 'saas' } }, '/settings/messaging')).toBe(true)
  })

  it('opens /settings/system for audit-only roles while keeping storage, export and maintenance booking routes denied', () => {
    const accessAuditOnly = { capabilities: ['access.audit.read'] }
    expect(canReachPath(accessAuditOnly, '/settings/system')).toBe(true)
    expect(canReachPath(accessAuditOnly, '/settings/system/storage')).toBe(false)
    expect(canReachPath(accessAuditOnly, '/settings/system/export')).toBe(false)
    expect(canReachPath(accessAuditOnly, '/settings/system/maintenance/new')).toBe(false)
    expect(canReachPath(accessAuditOnly, '/settings/system/maintenance/3/edit')).toBe(false)

    const financeAuditOn = {
      capabilities: ['finance.audit.read'],
      platform: { readable_features: ['finance.enabled'], writable_features: ['finance.enabled'] },
    }
    expect(canReachPath(financeAuditOn, '/settings/system')).toBe(true)
    expect(canReachPath(financeAuditOn, '/settings/system/storage')).toBe(false)
    expect(canReachPath(financeAuditOn, '/settings/system/maintenance/new')).toBe(false)
    expect(canReachPath({ capabilities: ['finance.audit.read'], platform: { readable_features: [], writable_features: [] } }, '/settings/system')).toBe(false)

    const hrPayrollAuditOn = {
      capabilities: ['hr.payroll.audit.read'],
      platform: { readable_features: ['hr.enabled', 'hr.payroll'], writable_features: ['hr.enabled', 'hr.payroll'] },
    }
    expect(canReachPath(hrPayrollAuditOn, '/settings/system')).toBe(true)
    expect(canReachPath({ capabilities: ['hr.payroll.audit.read'], platform: { readable_features: ['hr.enabled'], writable_features: ['hr.enabled'] } }, '/settings/system')).toBe(false)

    // Read-only tenant: Finance/HR settings & audit pages are write-gated, so aggregator routes stay closed while Access audit stays open.
    const readOnlyFinanceSetup = {
      capabilities: ['finance.setup.read'],
      platform: { readable_features: ['finance.enabled'], writable_features: [], read_only: true },
    }
    expect(canReachPath(readOnlyFinanceSetup, '/settings/messaging')).toBe(false)
    expect(firstAllowedPath(readOnlyFinanceSetup)).toBe('/account')

    const readOnlyFinanceAudit = {
      capabilities: ['finance.audit.read'],
      platform: { readable_features: ['finance.enabled'], writable_features: [], read_only: true },
    }
    expect(canReachPath(readOnlyFinanceAudit, '/settings/system')).toBe(false)
    expect(firstAllowedPath(readOnlyFinanceAudit)).toBe('/account')

    const readOnlyHrAudit = {
      capabilities: ['hr.payroll.audit.read'],
      platform: { readable_features: ['hr.enabled', 'hr.payroll'], writable_features: [], read_only: true },
    }
    expect(canReachPath(readOnlyHrAudit, '/settings/system')).toBe(false)
    expect(firstAllowedPath(readOnlyHrAudit)).toBe('/account')

    const readOnlyAccessAudit = {
      capabilities: ['access.audit.read'],
      platform: { readable_features: [], writable_features: [], read_only: true },
    }
    expect(canReachPath(readOnlyAccessAudit, '/settings/system')).toBe(true)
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

  it('keeps billing as pages of their own', () => {
    expect(page('billing').parts.map(p => p.to)).toEqual(['/subscription', '/subscription/change', '/subscription/status', '/subscription/branches', '/subscription/invoices'])
  })

  it('builds one page per application from the registered manifests', () => {
    const apps = () => appSettingsPages().map(candidate => candidate.to)
    expect(apps()).toEqual(['/settings/apps/projects', '/settings/apps/meetings', '/settings/apps/chat', '/settings/apps/hr', '/settings/apps/finance', '/settings/apps/ai', '/settings/apps/operations/processes', '/settings/apps/appointments', '/settings/apps/crm', '/settings/apps/sales', '/settings/apps/customers', '/settings/apps/products', '/settings/apps/inbox', '/settings/apps/helpdesk', '/settings/apps/telephony', '/settings/apps/inventory', '/settings/apps/purchase', '/settings/apps/subscriptions', '/settings/apps/healthcare', '/settings/apps/payments'])
    expect(page('payments').parts.map(p => [p.id, p.capability])).toEqual([['providers', 'payments.providers.manage'], ['buy-links', 'payments.links.manage'], ['orders', 'payments.settings.manage']])
    expect(page('meetings').parts.map(p => [p.id, p.capability])).toEqual([['schedule', 'meetings.settings.manage']])
    expect(page('chat').parts.map(p => [p.id, p.capability])).toEqual([['messages', 'chat.settings.manage']])
    expect(page('hr').parts.map(p => [p.id, p.capability])).toEqual([['work-week', 'hr.employees.manage'], ['leave', 'hr.leave.config'], ['payroll', 'hr.payroll.read'], ['audit', 'hr.payroll.audit.read'], ['shifts', 'hr.shifts.manage'], ['warnings', 'hr.warnings.manage'], ['insurance', 'hr.insurance.manage'], ['expenses', 'hr.expenses.config'], ['branch-access', 'hr.employees.manage']])
    expect(page('hr').groups).toEqual([
      { id: 'leave', labelKey: 'hr.workWeek.timeTab', parts: ['work-week', 'leave', 'shifts'] },
      { id: 'payroll', labelKey: 'settings.domains.hr.tabs.payroll', parts: ['payroll', 'insurance', 'expenses'] },
      { id: 'settings', labelKey: 'settings.domains.hr.tabs.settings', parts: ['warnings', 'branch-access', 'audit'] },
    ])
    expect(page('projects').parts.map(p => p.id)).toEqual(['project-creation', 'project-defaults', 'project-tools', 'project-approval', 'project-finance', 'project-change-categories', 'project-reminders', 'project-extensions', 'catalogs'])
    expect(page('projects').groups).toEqual([
      { id: 'basics', labelKey: 'settings.projects.groups.basics', parts: ['project-creation', 'project-defaults'] },
      { id: 'governance', labelKey: 'settings.projects.groups.governance', parts: ['project-tools', 'project-approval', 'project-finance', 'project-change-categories'] },
      { id: 'reminders', labelKey: 'settings.projects.groups.reminders', parts: ['project-reminders', 'project-extensions', 'catalogs'] },
    ])
    expect(page('finance').parts.map(p => [p.id, p.to, p.within])).toEqual([['setup', undefined, undefined], ['modules', undefined, undefined], ['approvals', undefined, undefined], ['presets', undefined, undefined], ['currency', undefined, undefined], ['currencies', '/settings/apps/finance/currencies', undefined], ['accounts', '/settings/apps/finance/accounts', undefined], ['journals', '/settings/apps/finance/journals', undefined], ['taxes', '/settings/apps/finance/taxes', undefined], ['fiscal-positions', '/settings/apps/finance/fiscal-positions', undefined], ['payment-terms', '/settings/apps/finance/payment-terms', undefined], ['asset-profiles', '/settings/apps/finance/asset-profiles', undefined], ['reconcile-models', '/settings/apps/finance/reconcile-models', undefined], ['analytic', undefined, undefined], ['credit-limits', undefined, undefined], ['closing', undefined, undefined], ['zatca', undefined, undefined], ['audit', undefined, '/settings/apps/finance/audit']])
    const pilot: AppManifest = {
      id: 'pilot', feature: 'pilot.enabled', routePrefixes: ['/pilot'], rail: [{ id: 'pilot', labelKey: 'nav.pilot', icon: 'i-lucide-handshake', to: '/pilot', order: 90 }], nav: [],
      settings: { id: 'pilot', labelKey: 'nav.pilot', icon: 'i-lucide-handshake', to: '/settings/apps/pilot', parts: [{ id: 'pipeline', labelKey: 'pilot.settings', icon: 'i-lucide-handshake', capability: 'pilot.settings.manage' }] },
    }
    withManifests([...appManifests, pilot], () => expect(apps()).toContain('/settings/apps/pilot'))
  })

  it('owns the paths beneath them, the subscription pages included', () => {
    expect(settingsPageForPath('/settings')).toBeNull()
    expect(settingsPageForPath('/settings/company#branding')?.id).toBe('company')
    expect(settingsPageForPath('/settings/team/users/3?x=1')?.id).toBe('team')
    expect(settingsPageForPath('/settings/apps/projects/catalogs/types')?.id).toBe('projects')
    expect(settingsPageForPath('/settings/apps/finance/audit')?.id).toBe('finance')
    expect(settingsPageForPath('/settings/apps/hr')?.id).toBe('hr')
    expect(settingsPageForPath('/subscription/invoices/4')?.id).toBe('billing')
    expect(settingsPageForPath('/settings/teams')).toBeNull()
  })

  it('sends a card to its page (with tab when multi-tab) and hash, and a part with its own page to that page', () => {
    expect(settingsPartTarget(page('company'), page('company').parts[4]!)).toEqual({ path: '/settings/company', query: { tab: 'settings' }, hash: '#branding' })
    expect(settingsPartTarget(page('team'), page('team').parts[1]!)).toEqual({ path: '/settings/team', hash: '#roles' })
    expect(settingsPartTarget(page('billing'), page('billing').parts[1]!)).toBe('/subscription/change')
    expect(settingsPartPath(page('company'), page('company').parts[4]!)).toBe('/settings/company?tab=settings#branding')
    expect(settingsPartPath(page('integrations'), page('integrations').parts[0]!)).toBe('/settings/integrations#connections')
    expect(settingsPartPath(page('system'), page('system').parts[1]!)).toBe('/settings/system?tab=settings#maintenance')
    expect(settingsPartPath(page('team'), page('team').parts[0]!)).toBe('/settings/team/users')
    expect(settingsPartPath(page('company'), { ...page('company').parts[0]!, within: '/settings/company/all' })).toBe('/settings/company/all')
  })

  it('opens a grouped part on its tab, and leaves an ungrouped part above the tabs', () => {
    expect(settingsPartGroup(page('crm'), 'terms')).toBe('basics')
    expect(settingsPartGroup(page('crm'), 'sources')).toBe('workflow')
    expect(settingsPartGroup(page('crm'), 'privacy')).toBe('privacy')
    expect(settingsPartGroup(page('crm'), 'preset')).toBeUndefined()
    expect(settingsPartGroup(page('company'), 'profile')).toBe('identity')
    expect(settingsPartGroup(page('company'), 'branding')).toBe('settings')
    expect(settingsPartTarget(page('crm'), part('crm', 'terms'))).toEqual({ path: '/settings/apps/crm', query: { tab: 'basics' }, hash: '#terms' })
    expect(settingsPartTarget(page('crm'), part('crm', 'preset'))).toEqual({ path: '/settings/apps/crm', hash: '#preset' })
    expect(settingsPartPath(page('crm'), part('crm', 'terms'))).toBe('/settings/apps/crm?tab=basics#terms')
    expect(settingsPartPath(page('crm'), part('crm', 'preset'))).toBe('/settings/apps/crm#preset')
    expect(settingsPartPath(page('projects'), part('projects', 'project-tools'))).toBe('/settings/apps/projects?tab=governance#project-tools')
    expect(settingsPartPath(page('hr'), part('hr', 'work-week'))).toBe('/settings/apps/hr?tab=leave#work-week')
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

  it('marks links active by withinPaths, excludeWithin, prefix, exact path or active card', () => {
    expect(isContextLinkActive('/settings/team/roles', { to: '/settings/team/users', within: '/settings/team' })).toBe(true)
    expect(isContextLinkActive('/settings/company', { to: '/settings/team/users', within: '/settings/team' })).toBe(false)
    expect(isContextLinkActive('/subscription/status', { to: '/subscription', exact: true })).toBe(false)
    expect(isContextLinkActive('/subscription/', { to: '/subscription', exact: true })).toBe(true)
    expect(isContextLinkActive('/settings/team/users', { to: '/settings', exact: true })).toBe(false)
    expect(isContextLinkActive('/settings/team/users/3', { to: '/settings/team/users' })).toBe(true)

    const salesDomainLink = { to: '/settings/apps/crm', withinPaths: ['/settings/apps/crm', '/settings/apps/sales', '/settings/apps/customers'] }
    expect(isContextLinkActive('/settings/apps/sales', salesDomainLink)).toBe(true)
    expect(isContextLinkActive('/settings/apps/customers', salesDomainLink)).toBe(true)
    expect(isContextLinkActive('/settings/apps/hr', salesDomainLink)).toBe(false)

    const integrationsDomainLink = {
      to: '/settings/integrations',
      withinPaths: ['/settings/integrations', '/settings/apps/payments'],
      excludeWithin: ['/settings/integrations/communications'],
    }
    expect(isContextLinkActive('/settings/integrations', integrationsDomainLink)).toBe(true)
    expect(isContextLinkActive('/settings/apps/payments', integrationsDomainLink)).toBe(true)
    expect(isContextLinkActive('/settings/integrations/communications', integrationsDomainLink)).toBe(false)
    expect(isContextLinkActive('/settings/integrations/communications/senders/new', integrationsDomainLink)).toBe(false)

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
