import { describe, it, expect } from 'vitest'
import { allNavItems, contextLinksForModule, featureForRailModule, hidePinnedNewProject, shellModuleList, visibleSettingsDomains, visibleSettingsPages, visibleShellModules, useNav } from '../shellModules'
import { activeManifests, appManifests, withManifests } from '../../../modules/manifests'
import type { AppManifest } from '../../../modules/types'
import { activeShellModule } from '../activeRoute'
import { visibleCommands } from '../paletteModel'
import { coreCounts } from '../../../modules/surfaces'
import { canReachPath } from '../../../utils/accessPolicy'
import { isContextLinkActive } from '../../useShellNavigation'

const employee = { role: 'employee', capabilities: ['pmo.tasks.read', 'pmo.projects.read', 'meetings.read', 'hr.employees.read', 'hr.departments.read', 'documents.items.read'] }
const admin = { role: 'admin', capabilities: [...employee.capabilities, 'access.users.read', 'access.roles.read', 'access.audit.read', 'settings.branding.manage', 'settings.subscription.manage'] }
const full = { role: 'admin', capabilities: ['liwan.internal', 'pmo.projects.read', 'pmo.projects.create', 'pmo.tasks.read', 'meetings.read', 'meetings.create', 'hr.employees.read', 'hr.departments.read', 'documents.items.read', 'pmo.settings.manage', 'access.users.read', 'access.roles.read', 'access.audit.read'] }

describe('capability-based navigation', () => {
  it('offers demo business navigation with no settings surfaces even with stale elevated capabilities', () => {
    const identity = { ...full, platform: { is_demo: true, readable_features: ['pmo.enabled', 'meetings.enabled', 'hr.enabled', 'documents.enabled', 'chat.enabled'], writable_features: ['pmo.enabled', 'meetings.enabled', 'hr.enabled', 'documents.enabled', 'chat.enabled'] } }
    expect(useNav(identity).some(item => item.to.startsWith('/settings'))).toBe(false)
    expect(visibleSettingsPages(identity)).toEqual([])
    expect(visibleShellModules(identity).map(item => item.id)).toEqual(expect.arrayContaining(['projects', 'meetings', 'hr', 'documents']))
    expect(visibleShellModules(identity).map(item => item.id)).not.toContain('settings')
  })

  it('keeps opposing commercial flags and capabilities isolated in interleaved navigation', async () => {
    const saas = { role: 'admin', is_root_company: true, capabilities: ['settings.subscription.manage', 'mail.domain.manage'], customerCommercialEnabled: true, commercial: { mode: 'saas' as const } }
    const dedicated = { ...saas, customerCommercialEnabled: false }
    const employee = { ...saas, capabilities: ['pmo.tasks.read'] }
    const check = async (identity: typeof saas, commercial: boolean) => {
      await Promise.resolve()
      const paths = useNav(identity).map(item => item.to)
      expect(paths.includes('/subscription')).toBe(commercial)
      expect(paths.includes('/settings/messaging?tab=channels#mail')).toBe(commercial)
      expect(paths).not.toContain('/settings/team/users')
      expect(contextLinksForModule('settings', identity).some(link => link.id === 'settings-billing')).toBe(commercial)
    }
    await Promise.all([check(saas, true), check(dedicated, false), check(employee, false), check(saas, true)])
  })
  it('hides the leave grant action from a vendor support account that holds the capability', () => {
    const capabilities = ['hr.leave.read', 'hr.leave.manage']
    const ids = (role: string) => contextLinksForModule('hr', { role, capabilities }, '/hr/leave').map(link => link.id)
    expect(ids('admin')).toContain('new-allocation')
    expect(ids('vendor')).not.toContain('new-allocation')
  })
  it('offers a vendor support account no chat entry, but keeps the chat settings', () => {
    const capabilities = ['chat.settings.manage']
    const offered = (role: string) => {
      const identity = { role, capabilities }
      return {
        nav: useNav(identity).filter(item => item.module === 'chat').map(item => item.to),
        rail: visibleShellModules(identity).map(module => module.id).includes('chat'),
        links: contextLinksForModule('chat', identity, '/chat').map(link => link.id),
        commands: visibleCommands(identity).map(command => command.id).filter(id => id.startsWith('chat.')),
        counts: coreCounts().filter(entry => canReachPath(identity, entry.to)).map(entry => entry.id).includes('chat'),
        settings: visibleSettingsPages(identity).map(({ page }) => page.id).includes('chat'),
      }
    }
    expect(offered('vendor')).toEqual({ nav: [], rail: false, links: [], commands: [], counts: false, settings: true })
    expect(offered('employee')).toEqual({ nav: ['/chat'], rail: true, links: ['new-chat', 'chat'], commands: ['chat.new-conversation'], counts: true, settings: true })
  })
  it('has no links before authenticated capabilities arrive', () => {
    expect(useNav(undefined)).toEqual([])
    expect(useNav({ role: 'admin' })).toEqual([])
  })
  it('groups the employee product pages without administrative links', () => {
    const nav = useNav(employee)
    expect(nav.map(item => item.to)).toEqual(['/', '/projects/dashboard', '/projects', '/tasks', '/meetings', '/meetings/follow-up', '/meetings/calendar', '/meetings/series', '/chat', '/hr', '/hr/departments', '/documents'])
    expect(nav.filter(item => item.group === 'hr')).toHaveLength(2)
    expect(nav.filter(item => item.group === 'chat')).toHaveLength(1)
    // Account and appearance live in the header, so an employee has no settings module.
    expect(nav.filter(item => item.group === 'settings')).toEqual([])
    expect(visibleShellModules(employee).map(module => module.id)).not.toContain('settings')
    expect(nav.filter(item => item.group === 'projects').map(item => item.to)).toEqual(['/projects/dashboard', '/projects', '/tasks'])
    expect(nav.map(item => item.to)).not.toContain('/settings/apps/projects')
    expect(nav.find(item => item.to === '/projects/dashboard')?.module).toBe('projects')
    expect(nav.find(item => item.to === '/projects')?.module).toBe('projects')
  })
  it('an access administrator does not inherit project settings', () => {
    const nav = useNav(admin)
    const paths = nav.map(item => item.to)
    expect(paths).toContain('/settings/team/users')
    expect(paths).toContain('/settings/team/roles')
    expect(paths).not.toContain('/settings/appearance')
    expect(paths).toContain('/settings/company?tab=settings#branding')
    expect(visibleShellModules(admin).find(module => module.id === 'settings')?.to).toBe('/settings')
    expect(paths.some(path => path.startsWith('/settings/apps/projects'))).toBe(false)
    // The subscription page is the approved in-workspace commercial surface; the flag is off in tests, and /settings/billing stays absent.
    expect(paths).not.toContain('/subscription')
    expect(paths).not.toContain('/settings/billing')
    expect(paths.some(path => path.startsWith('/settings/billing'))).toBe(false)
    expect(nav.find(item => item.to === '/settings/team/users')?.group).toBe('settings')
  })
  it('lists project settings under settings (apps), never in the projects group', () => {
    const nav = useNav({ ...admin, capabilities: [...admin.capabilities, 'pmo.settings.manage'] })
    const projects = nav.find(item => item.to === '/settings/apps/projects?tab=basics#project-creation')
    expect(projects?.group).toBe('settings')
    expect(projects?.module).toBe('settings')
    expect(projects?.labelKey).toBe('settings.projects.creation.title')
    expect(nav.filter(item => item.group === 'projects').map(item => item.to)).not.toContain('/settings/apps/projects?tab=basics#project-creation')
  })
  it('combines capabilities without duplicate paths or shortcuts; registered settings pages carry no shortcut', () => {
    const nav = useNav({ ...admin, capabilities: [...admin.capabilities, 'pmo.settings.manage'] })
    expect(new Set(nav.map(item => item.to)).size).toBe(nav.length)
    const shortcuts = nav.map(item => item.shortcut).filter(Boolean)
    expect(new Set(shortcuts).size).toBe(shortcuts.length)
    for (const shortcut of shortcuts) expect(shortcut).toMatch(/^[a-z0-9]$/)
    expect(nav.find(item => item.to === '/settings/apps/projects?tab=basics#project-creation')?.shortcut).toBe('')
    expect(nav.find(item => item.to === '/settings/company?tab=settings#branding')?.shortcut).toBe('i')
  })
  it('keeps zero duplicate .to paths in allNavItems and useNav across all capabilities (SaaS and non_saas)', () => {
    const allPaths = allNavItems().map(item => item.to)
    expect(new Set(allPaths).size).toBe(allPaths.length)
    const allCaps = [...new Set(allNavItems().flatMap(item => [item.capability, ...(item.anyCapabilities ?? [])]))]
    const nonSaasNav = useNav({ role: 'admin', is_root_company: true, capabilities: allCaps })
    expect(new Set(nonSaasNav.map(item => item.to)).size).toBe(nonSaasNav.length)
    expect(nonSaasNav.map(item => item.to)).not.toContain('/settings/messaging?tab=channels#mail')
    expect(nonSaasNav.map(item => item.to)).not.toContain('/subscription')
    const saasNav = useNav({ role: 'admin', is_root_company: true, capabilities: allCaps, customerCommercialEnabled: true, commercial: { mode: 'saas' } })
    expect(new Set(saasNav.map(item => item.to)).size).toBe(saasNav.length)
    expect(saasNav.map(item => item.to)).toContain('/settings/messaging?tab=channels#mail')
    expect(saasNav.map(item => item.to)).toContain('/subscription')
    expect(saasNav.find(item => item.to === '/settings/system?tab=settings#maintenance')?.shortcut).toBe('u')
    expect(saasNav.find(item => item.to === '/settings/integrations#connections')?.shortcut).toBe('w')
    expect(saasNav.find(item => item.to === '/subscription')?.shortcut).toBe('b')
  })
})

describe('subscription navigation', () => {
  const settingsAdmin = { role: 'admin', capabilities: ['settings.subscription.manage', 'access.users.read'] }
  it('is shown to settings readers only when the customer commercial flag is on', () => {
    expect(useNav(settingsAdmin).map(i => i.to)).not.toContain('/subscription')
    const nav = useNav({ ...settingsAdmin, customerCommercialEnabled: true })
    expect(nav.find(i => i.to === '/subscription')).toMatchObject({ group: 'settings', module: 'settings', labelKey: 'settings.sections.billing.package' })
    expect(useNav({ role: 'employee', capabilities: ['pmo.tasks.read'], customerCommercialEnabled: true }).map(i => i.to)).not.toContain('/subscription')
    expect(nav.map(i => i.to)).not.toContain('/settings/billing')
    const shortcuts = nav.map(i => i.shortcut).filter(Boolean)
    expect(new Set(shortcuts).size).toBe(shortcuts.length)
    expect(activeShellModule('/subscription/invoices/1')).toBe('settings')
  })
  it('keeps the reads in a branch session and drops every purchase step', () => {
    const branch = { ...settingsAdmin, is_root_company: false, customerCommercialEnabled: true }
    const root = useNav({ ...settingsAdmin, customerCommercialEnabled: true, is_root_company: true }).map(i => i.to)
    const paths = useNav(branch).map(i => i.to)
    // The root company buys; the branch reads the plan, its invoices and its branches, and quotes branch changes.
    expect(root).toEqual(expect.arrayContaining(['/subscription', '/subscription/change', '/subscription/branches']))
    expect(paths).toEqual(expect.arrayContaining(['/subscription', '/subscription/status', '/subscription/branches']))
    expect(paths).not.toContain('/subscription/change')
  })
  it('lists the maintenance settings for the root company only', () => {
    const identity = { capabilities: ['settings.maintenance.manage'] }
    const parts = (isRoot: boolean) => visibleSettingsPages({ ...identity, is_root_company: isRoot }).find(entry => entry.page.id === 'system')?.parts.map(part => part.id) ?? []
    expect(parts(true)).toContain('maintenance')
    expect(parts(false)).not.toContain('maintenance')
  })
  it('gives vendor support the reads and no purchase step, in the root company too', () => {
    const paths = useNav({ ...settingsAdmin, customerCommercialEnabled: true, role: 'vendor', is_root_company: true }).map(i => i.to)
    expect(paths).toEqual(expect.arrayContaining(['/subscription', '/subscription/status', '/subscription/branches', '/subscription/invoices']))
    expect(paths).not.toContain('/subscription/change')
  })
})

describe('contextual module links', () => {
  it('keeps a settings domain whose only open part serves a second right', () => {
    // A templates-only manager reaches inbox settings through the channels card's second capability; the domain
    // link must name the capability it holds, or the sidebar drops the domain it just admitted.
    const templatesManager = { capabilities: ['inbox.templates.manage'] }
    const links = contextLinksForModule('settings', templatesManager, '/settings/apps/inbox')
    expect(links.map(link => link.id)).toContain('settings-customer-support')
    expect(links.find(link => link.id === 'settings-customer-support')?.capability).toBe('inbox.templates.manage')
    // Single visible app in paired domain resolves dynamic title to that app's own label.
    expect(links.find(link => link.id === 'settings-customer-support')?.labelKey).toBe('inbox.title')
    // The palette, search and rail read `useNav`: the same alternative capability must admit the card there, and the
    // card's target is its page anchor, not the administrator-only channels directory.
    expect(useNav(templatesManager).map(item => item.to)).toContain('/settings/apps/inbox?tab=channels#channels')
    expect(visibleShellModules(templatesManager).map(module => module.id)).toContain('settings')
  })

  it('honors anyCapabilities and feature gates on module context links', () => {
    const withFeatures = (features: string[]) => ({
      capabilities: ['inbox.channels.manage'],
      platform: { readable_features: features, writable_features: features },
    })
    const open = contextLinksForModule('inbox', withFeatures(['inbox.enabled', 'inbox.whatsapp', 'inbox.flows']))
    expect(open.map(link => link.id)).toEqual(['inbox-templates', 'inbox-flows', 'inbox-rules'])
    const closed = contextLinksForModule('inbox', withFeatures(['inbox.enabled']))
    // The auto-reply board needs no module of its own.
    expect(closed.map(link => link.id)).toEqual(['inbox-rules'])
  })

  it('gates and pins meeting and chat creation links', () => {
    const internal = { capabilities: ['liwan.internal', 'meetings.read', 'meetings.create'] }
    expect(contextLinksForModule('meetings', internal)[0]).toMatchObject({ id: 'new-meeting', pinned: true, capability: 'meetings.create' })
    expect(contextLinksForModule('meetings', employee).some(link => link.id === 'new-meeting')).toBe(false)
    expect(contextLinksForModule('chat', internal)[0]).toMatchObject({ id: 'new-chat', pinned: true, capability: 'liwan.internal' })
  })

  it('keeps task creation out of the sidebar and selects one HR action for each context', () => {
    const taskCreator = { capabilities: ['pmo.tasks.read', 'pmo.tasks.create'] }
    expect(contextLinksForModule('projects', taskCreator).map(link => link.id)).toEqual(['tasks'])
    expect(contextLinksForModule('projects', full).some(link => link.id === 'new-task')).toBe(false)

    const hrManager = { capabilities: ['hr.employees.read', 'hr.employees.manage', 'hr.departments.read', 'hr.departments.manage', 'documents.items.read', 'documents.items.manage'] }
    expect(contextLinksForModule('hr', hrManager, '/hr').filter(link => link.pinned).map(link => link.id)).toEqual(['new-employee'])
    expect(contextLinksForModule('hr', hrManager, '/hr/departments').filter(link => link.pinned).map(link => link.id)).toEqual(['new-department'])
    expect(contextLinksForModule('documents', hrManager, '/documents').filter(link => link.pinned).map(link => link.id)).toEqual(['new-document'])
    expect(contextLinksForModule('hr', hrManager, '/hr/departments/7').filter(link => link.pinned).map(link => link.id)).toEqual(['new-department'])
  })

  it('lists flat settings domain links in Platform and Apps groups with no nested sub-list children', () => {
    expect(contextLinksForModule('settings', employee)).toEqual([])
    const ids = (identity: typeof admin, path?: string) => contextLinksForModule('settings', identity, path).map(link => link.id)
    // admin holds access.audit.read, which also opens System (audit tab).
    expect(ids(admin)).toEqual(['settings-company', 'settings-team', 'settings-system'])
    expect(ids(admin, '/settings/team/roles/3')).toEqual(['settings-company', 'settings-team', 'settings-system'])
    expect(ids(admin, '/settings/company')).toEqual(['settings-company', 'settings-team', 'settings-system'])
    // Adding settings.company.read never opens Messaging on its own.
    expect(ids({ ...admin, capabilities: [...admin.capabilities, 'settings.company.read'] }, '/settings/company#contact')).toEqual(['settings-company', 'settings-team', 'settings-system'])
    // No sub-list section links leak into the flat settings sidebar.
    expect(contextLinksForModule('settings', admin, '/settings/team/users').some(link => link.section)).toBe(false)
    // The settings palette/search item still gates tax by `company_tax.enabled`.
    const taxSection = { capabilities: ['settings.company.read'], platform: { readable_features: ['company_tax.enabled'], writable_features: ['company_tax.enabled'] } }
    expect(useNav(taxSection).map(item => item.to)).toContain('/settings/company?tab=settings#tax')
    const noTaxSection = { capabilities: ['settings.company.read'], platform: { readable_features: [], writable_features: [] } }
    expect(useNav(noTaxSection).map(item => item.to)).not.toContain('/settings/company?tab=settings#tax')
    expect(visibleSettingsPages(taxSection).find(e => e.page.id === 'company')?.parts.map(p => p.id)).toContain('tax')
    expect(visibleSettingsPages(noTaxSection).find(e => e.page.id === 'company')?.parts.map(p => p.id)).not.toContain('tax')
    expect(contextLinksForModule('settings', admin).find(link => link.id === 'settings-team')).toMatchObject({ to: '/settings/team', within: '/settings/team', tint: 'indigo', group: 'settings.domains.groups.platform' })
    expect(contextLinksForModule('settings', admin).find(link => link.id === 'settings-company')).toMatchObject({ to: '/settings/company', within: '/settings/company', tint: 'ink', group: 'settings.domains.groups.platform' })
  })

  it('groups paired app pages under one domain link with dynamic single-app titles and multi-prefix active matching', () => {
    const crmOnly = { capabilities: ['crm.settings.read'] }
    const crmLinks = contextLinksForModule('settings', crmOnly, '/settings/apps/crm')
    expect(crmLinks.map(link => link.id)).toEqual(['settings-sales-customers'])
    expect(crmLinks[0]).toMatchObject({
      labelKey: 'nav.crm',
      to: '/settings/apps/crm',
      tint: 'blue',
      group: 'settings.domains.groups.apps',
      withinPaths: ['/settings/apps/crm'],
    })
    expect(useNav(crmOnly).find(item => item.to === '/settings/apps/crm?tab=workflow#sources')).toMatchObject({ group: 'settings', module: 'settings' })

    const crmAndSales = { capabilities: ['crm.settings.read', 'sales.settings.manage'] }
    const pairedLinks = contextLinksForModule('settings', crmAndSales, '/settings/apps/sales')
    expect(pairedLinks.map(link => link.id)).toEqual(['settings-sales-customers'])
    expect(pairedLinks[0]).toMatchObject({
      labelKey: 'settings.domains.sales-customers.title',
      to: '/settings/apps/crm',
      tint: 'blue',
    })
    expect(isContextLinkActive('/settings/apps/sales', pairedLinks[0]!)).toBe(true)
    expect(isContextLinkActive('/settings/apps/sales/templates', pairedLinks[0]!)).toBe(true)
    expect(isContextLinkActive('/settings/apps/crm', pairedLinks[0]!)).toBe(true)
  })

  it('groups work-projects apps together and respects application feature gates', () => {
    const pmoAdmin = { capabilities: ['pmo.settings.manage', 'operations.processes.manage'] }
    const apps = (identity: typeof pmoAdmin, path: string) => contextLinksForModule('settings', identity, path)
    // pmo.settings.manage opens Messaging (reminders) and Work & Projects (projects + operations).
    expect(apps(pmoAdmin, '/settings/apps/projects').map(link => link.id)).toEqual(['settings-messaging', 'settings-work-projects'])
    expect(apps(pmoAdmin, '/settings/apps/projects').find(link => link.id === 'settings-work-projects')).toMatchObject({
      group: 'settings.domains.groups.apps',
      labelKey: 'settings.domains.work-projects.title',
      to: '/settings/apps/projects',
    })
    const opsOnly = { capabilities: ['operations.processes.manage'] }
    expect(apps(opsOnly, '/settings/apps/operations/processes')).toMatchObject([
      { id: 'settings-work-projects', labelKey: 'operations.title', to: '/settings/apps/operations/processes', group: 'settings.domains.groups.apps' },
    ])
    const baseOperations = { ...pmoAdmin, platform: { readable_features: ['pmo.enabled'], writable_features: ['pmo.enabled'] } }
    expect(visibleSettingsPages(baseOperations).map(({ page }) => page.id)).toEqual(['messaging', 'projects', 'operations'])
    expect(contextLinksForModule('projects', full).map(link => link.id).at(-1)).not.toBe('project-settings')
    expect(contextLinksForModule('projects', employee).map(link => link.id)).not.toContain('project-settings')
  })

  it('places all 6 platform domains before app domains in fixed order, with R8 gating for billing and mail', () => {
    const fullSettings = {
      role: 'admin',
      is_root_company: true,
      capabilities: [
        'settings.company.read', 'access.users.read', 'settings.maintenance.manage',
        'integrations.read', 'mail.domain.manage', 'pmo.settings.manage', 'hr.leave.config',
        'settings.branding.manage',
        'settings.subscription.manage',
      ],
    }
    // non_saas: billing domain and mail part are both hidden.
    const nonSaasLinks = contextLinksForModule('settings', fullSettings, '/settings/apps/projects')
    expect(nonSaasLinks.map(link => link.id)).toEqual([
      'settings-company', 'settings-team', 'settings-messaging', 'settings-integrations', 'settings-system',
      'settings-hr', 'settings-work-projects',
    ])
    expect(visibleSettingsPages(fullSettings).find(e => e.page.id === 'messaging')?.parts.map(p => p.id)).not.toContain('mail')
    expect(visibleSettingsDomains({ capabilities: ['mail.domain.manage'] })).toEqual([])

    const saasTenant = { customerCommercialEnabled: true, commercial: { mode: 'saas' as const } }
    const saasLinks = contextLinksForModule('settings', { ...fullSettings, ...saasTenant }, '/settings/apps/projects')
    expect(saasLinks.map(link => link.id)).toEqual([
      'settings-company', 'settings-team', 'settings-messaging', 'settings-integrations', 'settings-system', 'settings-billing',
      'settings-hr', 'settings-work-projects',
    ])
    expect(saasLinks.filter(link => link.group === 'settings.domains.groups.platform').map(link => link.id)).toEqual([
      'settings-company', 'settings-team', 'settings-messaging', 'settings-integrations', 'settings-system', 'settings-billing',
    ])
    expect(saasLinks.filter(link => link.group === 'settings.domains.groups.apps').map(link => link.id)).toEqual([
      'settings-hr', 'settings-work-projects',
    ])
    expect(visibleSettingsPages({ ...fullSettings, ...saasTenant }).find(e => e.page.id === 'messaging')?.parts.map(p => p.id)).toContain('mail')
    expect(visibleSettingsDomains({ capabilities: ['mail.domain.manage'], ...saasTenant }).map(d => d.domain.id)).toEqual(['messaging'])

    // Communications lights messaging, never integrations.
    const messagingLink = saasLinks.find(link => link.id === 'settings-messaging')!
    const integrationsLink = saasLinks.find(link => link.id === 'settings-integrations')!
    expect(isContextLinkActive('/settings/integrations/communications', messagingLink)).toBe(true)
    expect(isContextLinkActive('/settings/integrations/communications', integrationsLink)).toBe(false)
    expect(isContextLinkActive('/settings/integrations', integrationsLink)).toBe(true)
    expect(isContextLinkActive('/settings/integrations', messagingLink)).toBe(false)
  })

  it('lists system settings with the server icon and keeps its visible parts in page order (storage, maintenance, export)', () => {
    const systemAdmin = {
      role: 'admin',
      is_root_company: true,
      capabilities: ['settings.company.manage', 'settings.maintenance.manage', 'tenant.export'],
    }
    const links = contextLinksForModule('settings', systemAdmin, '/settings/system')
    expect(links.find(link => link.id === 'settings-system')).toMatchObject({ icon: 'i-lucide-server', tint: 'ink' })
    expect(visibleSettingsPages(systemAdmin).find(entry => entry.page.id === 'system')?.parts.map(part => part.id)).toEqual(['storage', 'maintenance', 'export'])
  })

  it('exposes the system domain and audit nav item to audit-only roles without leaking storage or maintenance', () => {
    const accessAuditOnly = { capabilities: ['access.audit.read'] }
    expect(contextLinksForModule('settings', accessAuditOnly, '/settings/system').map(link => link.id)).toEqual(['settings-team', 'settings-system'])
    expect(visibleSettingsPages(accessAuditOnly).find(entry => entry.page.id === 'system')?.parts.map(part => part.id)).toEqual(['audit'])
    expect(useNav(accessAuditOnly).map(item => item.to)).toContain('/settings/system?tab=audit#audit')

    const financeAuditOnly = {
      capabilities: ['finance.audit.read'],
      platform: { readable_features: ['finance.enabled'], writable_features: ['finance.enabled'] },
    }
    expect(contextLinksForModule('settings', financeAuditOnly, '/settings/system').map(link => link.id)).toEqual(['settings-system', 'settings-finance'])
    expect(visibleSettingsPages(financeAuditOnly).find(entry => entry.page.id === 'system')?.parts.map(part => part.id)).toEqual(['audit'])
    expect(useNav(financeAuditOnly).map(item => item.to)).toContain('/settings/system?tab=audit#audit')

    const financeAuditClosed = {
      capabilities: ['finance.audit.read'],
      platform: { readable_features: [], writable_features: [] },
    }
    expect(contextLinksForModule('settings', financeAuditClosed, '/settings/system')).toEqual([])
  })

  it('tightens messaging domain parts for settings.company.read, integrations.read, and chat.settings.manage', () => {
    const companyOnly = { capabilities: ['settings.company.read'] }
    expect(visibleSettingsDomains(companyOnly).map(entry => entry.domain.id)).toEqual(['company'])
    expect(contextLinksForModule('settings', companyOnly).map(link => link.id)).toEqual(['settings-company'])

    const integrationsOnly = { capabilities: ['integrations.read'] }
    expect(visibleSettingsPages(integrationsOnly).find(entry => entry.page.id === 'messaging')?.parts.map(part => part.id)).toEqual(['communications'])
    expect(contextLinksForModule('settings', integrationsOnly).map(link => link.id)).toEqual(['settings-messaging', 'settings-integrations'])

    const chatOnly = { capabilities: ['chat.settings.manage'] }
    expect(visibleSettingsPages(chatOnly).find(entry => entry.page.id === 'messaging')?.parts.map(part => part.id)).toEqual(['messaging-general'])
    expect(contextLinksForModule('settings', chatOnly).map(link => link.id)).toEqual(['settings-messaging'])

    const templatesOnly = { capabilities: ['mail.templates.manage'] }
    expect(visibleSettingsPages(templatesOnly).find(entry => entry.page.id === 'messaging')?.parts.map(part => part.id)).toEqual(['templates'])
    expect(useNav(templatesOnly).map(item => item.to)).toContain('/settings/messaging?tab=reminders#templates')
    expect(useNav(templatesOnly).map(item => item.to)).not.toContain('/settings/messaging/templates')
    const templateLinks = contextLinksForModule('settings', templatesOnly, '/settings/messaging/templates/finance.payment_reminder')
    expect(templateLinks.map(link => link.id)).toEqual(['settings-messaging'])
    expect(isContextLinkActive('/settings/messaging/templates/finance.payment_reminder', templateLinks[0]!)).toBe(true)
  })

  it('keeps read-only tenant finance/hr aggregator capabilities out of messaging and system while keeping access audit open', () => {
    const readOnlyFinanceSetup = {
      capabilities: ['finance.setup.read'],
      platform: { readable_features: ['finance.enabled'], writable_features: [], read_only: true },
    }
    expect(visibleSettingsPages(readOnlyFinanceSetup)).toEqual([])
    expect(visibleSettingsDomains(readOnlyFinanceSetup)).toEqual([])
    expect(contextLinksForModule('settings', readOnlyFinanceSetup)).toEqual([])
    expect(useNav(readOnlyFinanceSetup).map(item => item.to)).not.toContain('/settings/messaging?tab=reminders#reminders')

    const readOnlyFinanceAudit = {
      capabilities: ['finance.audit.read'],
      platform: { readable_features: ['finance.enabled'], writable_features: [], read_only: true },
    }
    expect(visibleSettingsPages(readOnlyFinanceAudit)).toEqual([])
    expect(visibleSettingsDomains(readOnlyFinanceAudit)).toEqual([])
    expect(contextLinksForModule('settings', readOnlyFinanceAudit)).toEqual([])
    expect(useNav(readOnlyFinanceAudit).map(item => item.to)).not.toContain('/settings/system?tab=audit#audit')

    const readOnlyHrAudit = {
      capabilities: ['hr.payroll.audit.read'],
      platform: { readable_features: ['hr.enabled', 'hr.payroll'], writable_features: [], read_only: true },
    }
    expect(visibleSettingsPages(readOnlyHrAudit)).toEqual([])
    expect(visibleSettingsDomains(readOnlyHrAudit)).toEqual([])
    expect(contextLinksForModule('settings', readOnlyHrAudit)).toEqual([])
    expect(useNav(readOnlyHrAudit).map(item => item.to)).not.toContain('/settings/system?tab=audit#audit')

    const readOnlyAccessAudit = {
      capabilities: ['access.audit.read'],
      platform: { readable_features: [], writable_features: [], read_only: true },
    }
    expect(visibleSettingsPages(readOnlyAccessAudit).find(entry => entry.page.id === 'system')?.parts.map(part => part.id)).toEqual(['audit'])
    expect(visibleSettingsDomains(readOnlyAccessAudit).map(entry => entry.domain.id)).toEqual(['team', 'system'])
    expect(contextLinksForModule('settings', readOnlyAccessAudit).map(link => link.id)).toEqual(['settings-team', 'settings-system'])
    expect(useNav(readOnlyAccessAudit).map(item => item.to)).toContain('/settings/system?tab=audit#audit')
  })

  it('lists the billing domain in the settings sidebar only where the commercial flag is on', () => {
    const settingsAdmin = { role: 'admin', capabilities: ['settings.branding.manage', 'settings.subscription.manage'], is_root_company: true }
    expect(contextLinksForModule('settings', settingsAdmin, '/subscription').map(link => link.id)).not.toContain('settings-billing')
    const links = contextLinksForModule('settings', { ...settingsAdmin, customerCommercialEnabled: true }, '/subscription/status')
    expect(links.map(link => link.id)).toEqual(['settings-company', 'settings-billing'])
    expect(links.find(link => link.id === 'settings-billing')).toMatchObject({ to: '/subscription', tint: 'sky', group: 'settings.domains.groups.platform' })
    expect(isContextLinkActive('/subscription/status', links.find(link => link.id === 'settings-billing')!)).toBe(true)
    expect(activeShellModule('/subscription/invoices')).toBe('settings')
  })
})

// Additional applications may join the rail without editing these tests: compare only today's module ids.
const TODAY = ['home', 'projects', 'meetings', 'chat', 'hr', 'settings']
const today = (ids: string[]) => ids.filter(id => TODAY.includes(id))

describe('tasks app navigation', () => {
  const taskUser = { role: 'employee', capabilities: ['tasks.tasks.read'] }
  it('shows /work in the nav and the rail for tasks.tasks.read', () => {
    // The personal task application's one destination is «أعمالي» (/work) since the two pages merged (2026-11-21).
    expect(useNav(taskUser).map(item => item.to)).toContain('/work')
    expect(visibleShellModules(taskUser).find(item => item.id === 'tasks')?.to).toBe('/work')
    expect(useNav(employee).map(item => item.to)).not.toContain('/work')
  })
})

describe('module rail', () => {
  it('orders rail modules home, projects, meetings, chat, hr with utilities anchored after them', () => {
    expect(today(visibleShellModules(full).map(item => item.id))).toEqual(['home', 'projects', 'meetings', 'chat', 'hr', 'settings'])
    expect(visibleShellModules(full).find(item => item.id === 'home')?.to).toBe('/')
    expect(visibleShellModules(full).find(item => item.id === 'projects')?.to).toBe('/projects')
    expect(visibleShellModules(full).find(item => item.id === 'hr')?.labelKey).toBe('nav.hr')
    expect(visibleShellModules(full).map(item => item.id as string)).not.toContain('tasks')
    expect(visibleShellModules(full).map(item => item.id as string)).not.toContain('reports')
  })

  it('selects permitted module destinations without legacy group leakage', () => {
    const taskOnly = visibleShellModules({ capabilities: ['pmo.tasks.read'] })
    expect(today(taskOnly.map(item => item.id))).toEqual(['home', 'projects', 'chat'])
    expect(taskOnly.find(item => item.id === 'projects')?.to).toBe('/tasks')
    const departmentOnly = visibleShellModules({ capabilities: ['hr.departments.read'] })
    expect(departmentOnly.find(item => item.id === 'hr')?.to).toBe('/hr/departments')
    expect(visibleShellModules(undefined)).toEqual([])
  })
})

describe('projects dashboard navigation', () => {
  it('opens foundation Home at the root and Projects at the list without a separate Reports module', () => {
    const modules = visibleShellModules(employee)
    expect(modules.find(item => item.id === 'home')?.to).toBe('/')
    expect(modules.find(item => item.id === 'projects')?.to).toBe('/projects')
    expect(modules.map(item => item.id as string)).not.toContain('reports')
    expect(activeShellModule('/projects/dashboard')).toBe('projects')
  })
  it('orders creation, overview, all projects, and tasks with real capability gates', () => {
    const creator = { capabilities: ['pmo.projects.read', 'pmo.projects.create', 'pmo.tasks.read'] }
    expect(contextLinksForModule('projects', creator).map(link => link.id)).toEqual(['new-project', 'project-dashboard', 'projects', 'tasks'])
    expect(contextLinksForModule('home', creator)).toEqual([])
    expect(contextLinksForModule('projects', employee).map(link => link.id)).toEqual(['project-dashboard', 'projects', 'tasks'])
    expect(contextLinksForModule('projects', { capabilities: ['pmo.projects.read'] }).map(link => link.id)).toEqual(['project-dashboard', 'projects'])
    expect(contextLinksForModule('projects', employee).map(link => link.labelKey)).toEqual(['projects.dashboard.title', 'nav.projects', 'nav.tasks'])
    expect(contextLinksForModule('projects', full).some(link => ['my-projects', 'archived-tasks', 'project-system-settings', 'summary', 'current-project-settings'].includes(link.id))).toBe(false)
    expect(contextLinksForModule('projects', undefined)).toEqual([])
  })
  it('hides the pinned new-project action on the list, create form and inside a project', () => {
    expect(hidePinnedNewProject('/projects')).toBe(true)
    expect(hidePinnedNewProject('/projects/new')).toBe(true)
    expect(hidePinnedNewProject('/projects/40')).toBe(true)
    expect(hidePinnedNewProject('/projects/40/tasks/701')).toBe(true)
    expect(hidePinnedNewProject('/projects/dashboard')).toBe(false)
    // hidePinnedNewProject shares normalizedPath with the route helpers, so a
    // trailing slash or a query string must not reopen the pinned action.
    expect(hidePinnedNewProject('/projects/')).toBe(true)
    expect(hidePinnedNewProject('/projects?mine=1')).toBe(true)
    expect(hidePinnedNewProject('/projects/40/?tab=tasks')).toBe(true)
  })
  it('orders meetings as list, calendar, recurring series after the pinned create action', () => {
    expect(contextLinksForModule('meetings', full).map(link => link.id)).toEqual(['new-meeting', 'meetings', 'meeting-followup', 'meeting-calendar', 'meeting-series'])
    expect(contextLinksForModule('hr', full, '/hr').map(link => link.labelKey)).toEqual(['hr.nav.people', 'nav.employees', 'nav.departments'])
  })
})

const pilot: AppManifest = {
  id: 'pilot',
  feature: 'pilot.enabled',
  routePrefixes: ['/pilot'],
  rail: [{ id: 'pilot', labelKey: 'nav.pilot', icon: 'i-lucide-handshake', to: '/pilot', order: 60 }],
  nav: [
    { to: '/pilot', labelKey: 'nav.pilotLeads', icon: 'i-lucide-handshake', shortcut: 'j', capability: 'pilot.leads.read' },
    { to: '/pilot/deals', labelKey: 'nav.pilotDeals', icon: 'i-lucide-banknote', shortcut: 'd', capability: 'pilot.deals.read' },
  ],
  contextLinks: () => [{ id: 'new-lead', labelKey: 'nav.newLead', icon: 'i-lucide-plus', to: '/pilot/leads/new', capability: 'pilot.leads.create', pinned: true }],
}
const pilotIdentity = {
  role: 'employee',
  capabilities: ['pilot.leads.read', 'pilot.leads.create', 'pilot.deals.read'],
  platform: { readable_features: ['pilot.enabled'], writable_features: ['pilot.enabled'] },
}

describe('navigation built from app manifests', () => {
  it('keeps shortcuts unique across manifests and foundation items', () => {
    const shortcuts = allNavItems().map(item => item.shortcut).filter(Boolean)
    expect(new Set(shortcuts).size).toBe(shortcuts.length)
    for (const shortcut of shortcuts) expect(shortcut).toMatch(/^[a-z0-9]$/)
  })
  it('lists the rail in order from the manifests', () => {
    const ids = shellModuleList().map(module => module.id as string)
    // Today's modules keep their relative order; the tasks module (order 15) sits between home and projects,
    // and any other additional application sits between hr and the foundation modules.
    expect(today(ids)).toEqual(TODAY)
    expect(new Set(ids).size).toBe(ids.length)
    expect(ids.indexOf('tasks')).toBe(ids.indexOf('home') + 1)
    expect(ids.indexOf('projects')).toBe(ids.indexOf('tasks') + 1)
    const firstFoundation = ids.indexOf('settings')
    for (const id of ids.filter(id => !TODAY.includes(id) && id !== 'tasks')) {
      expect(ids.indexOf(id)).toBeGreaterThan(ids.indexOf('hr'))
      expect(ids.indexOf(id)).toBeLessThan(firstFoundation)
    }
  })
  it('shows a new application in the rail, nav, sidebar and active module with no foundation edit', () => {
    withManifests([...appManifests, pilot], () => {
      expect(useNav(pilotIdentity).map(item => [item.to, item.group, item.module])).toEqual([['/', undefined, 'home'], ['/pilot', 'pilot', 'pilot'], ['/pilot/deals', 'pilot', 'pilot']])
      expect(shellModuleList().map(module => module.id)).toContain('pilot')
      expect(visibleShellModules(pilotIdentity).map(module => module.id)).toEqual(['home', 'pilot'])
      expect(activeShellModule('/pilot/deals/4')).toBe('pilot')
      expect(contextLinksForModule('pilot', pilotIdentity).map(link => link.id)).toEqual(['new-lead'])
      expect(featureForRailModule('pilot')).toBe('pilot.enabled')
    })
    expect(activeShellModule('/pilot')).toBeNull()
    expect(useNav(pilotIdentity).map(item => item.to)).toEqual(['/'])
    expect(shellModuleList().map(module => module.id)).not.toContain('pilot')
  })
  it('hides a new application whose feature is closed and treats unknown rail modules as gated', () => {
    withManifests([...appManifests, pilot], () => {
      const closed = { ...pilotIdentity, platform: { readable_features: ['hr.enabled'], writable_features: [] } }
      expect(useNav(closed).map(item => item.to)).toEqual(['/'])
      expect(featureForRailModule('nope')).toBeUndefined()
      expect(featureForRailModule('settings')).toBeNull()
    })
  })
  it('hides an internal-access item whose rail module no manifest declares', () => {
    const ghost: AppManifest = { ...pilot, nav: [{ to: '/pilot/ghost', labelKey: 'nav.ghost', icon: 'i-lucide-ghost', shortcut: '', capability: 'liwan.internal', module: 'ghost' }] }
    withManifests([...appManifests, ghost], () => {
      expect(featureForRailModule('ghost')).toBeUndefined()
      expect(useNav(pilotIdentity).map(item => item.to)).not.toContain('/pilot/ghost')
    })
  })
})

describe('settings groups follow their application feature', () => {
  const gated = activeManifests().filter(manifest => manifest.settings && manifest.feature)
  const settingsOf = (manifest: AppManifest) => manifest.settings!
  const allCapabilities = [...new Set(activeManifests().flatMap(manifest => (manifest.settings?.parts ?? []).flatMap(part => [part.capability, ...(part.anyCapabilities ?? [])])))]
  const allFeatures = [...new Set([
    ...activeManifests().flatMap(manifest => manifest.feature ? [manifest.feature] : []),
    ...activeManifests().flatMap(manifest => (manifest.settings?.parts ?? []).flatMap(part => part.feature ? [part.feature] : [])),
  ])]
  const identityWithout = (closed: string[]) => {
    const open = allFeatures.filter(feature => !closed.includes(feature))
    return { role: 'admin', capabilities: allCapabilities, platform: { readable_features: open, writable_features: open } }
  }
  const readOnlyIdentity = (feature: string) => {
    const { platform, ...rest } = identityWithout([])
    return { ...rest, platform: { ...platform, writable_features: platform.writable_features.filter(key => key !== feature) } }
  }
  const visiblePageIds = (identity: ReturnType<typeof identityWithout>) => visibleSettingsPages(identity).map(({ page }) => page.id)

  it('derives a non-empty list of feature-gated settings applications from the manifests', () => {
    expect(gated.length).toBeGreaterThan(0)
  })

  it.each(gated.map(manifest => [manifest.id, manifest] as const))('%s: its settings group is listed with the feature open and gone with it closed', (_id, manifest) => {
    const page = settingsOf(manifest)
    const withAll = visibleSettingsPages(identityWithout([]))
    expect(withAll.map(entry => entry.page.id)).toContain(page.id)

    const closed = visibleSettingsPages(identityWithout([manifest.feature!]))
    expect(closed.map(entry => entry.page.id)).not.toContain(page.id)
    const leaked = closed.flatMap(entry => entry.parts.map(part => part.to ?? entry.page.to)).filter(path => path === page.to || path.startsWith(`${page.to}/`))
    expect(leaked).toEqual([])
    for (const other of gated.filter(candidate => candidate.id !== manifest.id)) {
      expect(closed.map(entry => entry.page.id)).toContain(settingsOf(other).id)
    }
  })

  // An application that declares `opensReadOnly` shows its pages for reading; a settings page declared so also holds an
  // act a read-only tenant keeps (the AI acknowledgement is withdrawn there).
  const isReadable = (manifest: AppManifest) => Boolean(manifest.opensReadOnly || settingsOf(manifest).opensReadOnly)
  const opensReadOnly = gated.filter(isReadable)
  it('opens read-only the assistant and the outward applications only', () => {
    expect(opensReadOnly.map(manifest => manifest.id).sort()).toEqual(['ai', 'inbox', 'payments', 'telephony'])
  })
  it.each(opensReadOnly.map(manifest => [manifest.id, manifest] as const))('%s: its settings group stays listed while its feature is readable but not writable', (_id, manifest) => {
    expect(visiblePageIds(readOnlyIdentity(manifest.feature!))).toContain(settingsOf(manifest).id)
  })

  it.each(gated.filter(manifest => !isReadable(manifest)).map(manifest => [manifest.id, manifest] as const))('%s: its settings group is gone while its feature is readable but not writable', (_id, manifest) => {
    const page = settingsOf(manifest)
    const readOnly = visibleSettingsPages(readOnlyIdentity(manifest.feature!))
    expect(readOnly.map(entry => entry.page.id)).not.toContain(page.id)
    const leaked = readOnly.flatMap(entry => entry.parts.map(part => part.to ?? entry.page.to)).filter(path => path === page.to || path.startsWith(`${page.to}/`))
    expect(leaked).toEqual([])
    for (const other of gated.filter(candidate => candidate.id !== manifest.id)) {
      expect(readOnly.map(entry => entry.page.id)).toContain(settingsOf(other).id)
    }
  })

  it('keeps the settings group of an application with no feature while every optional feature is closed', () => {
    const always = activeManifests().filter(manifest => manifest.settings && manifest.feature === null)
    expect(always.length).toBeGreaterThan(0)
    const ids = visiblePageIds(identityWithout(allFeatures))
    for (const manifest of always) expect(ids).toContain(settingsOf(manifest).id)
    for (const manifest of gated) expect(ids).not.toContain(settingsOf(manifest).id)
  })
})

describe('root-only settings parts', () => {
  const systemParts = (identity: Parameters<typeof visibleSettingsPages>[0]) =>
    visibleSettingsPages(identity).find(({ page }) => page.id === 'system')?.parts.map(part => part.id) ?? []
  const tenantExport = { capabilities: ['tenant.export'] }
  it('keeps the data export to the root company and to the identity-less breadcrumb', () => {
    expect(systemParts({ ...tenantExport, is_root_company: true })).toContain('export')
    expect(systemParts({ ...tenantExport, is_root_company: false })).not.toContain('export')
    // A session that never states the flag is a branch, as the /me contract defaults it.
    expect(systemParts(tenantExport)).not.toContain('export')
    expect(systemParts(undefined)).toContain('export')
  })

  it('includes /setup in useNav (⌘K Go to) only for root-company users with settings.company.manage', () => {
    const manager = { capabilities: ['settings.company.manage'] }
    expect(useNav({ ...manager, is_root_company: true }).find(item => item.to === '/setup')).toMatchObject({
      labelKey: 'setup.title',
      icon: 'i-lucide-list-checks',
      group: 'settings',
      module: 'settings',
    })
    expect(useNav({ ...manager, is_root_company: false }).map(item => item.to)).not.toContain('/setup')
    expect(useNav(manager).map(item => item.to)).not.toContain('/setup')
    expect(useNav({ capabilities: ['settings.company.read'], is_root_company: true }).map(item => item.to)).not.toContain('/setup')
  })
})
