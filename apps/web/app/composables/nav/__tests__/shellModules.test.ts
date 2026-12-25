import { describe, it, expect, vi } from 'vitest'
import { allNavItems, contextLinksForModule, featureForRailModule, hidePinnedNewProject, shellModuleList, visibleSettingsPages, visibleShellModules, useNav } from '../shellModules'
import { activeManifests, appManifests, withManifests } from '../../../modules/manifests'
import type { AppManifest } from '../../../modules/types'
import { activeShellModule } from '../activeRoute'
import { visibleCommands } from '../paletteModel'
import { coreCounts } from '../../../modules/surfaces'
import { canReachPath } from '../../../utils/accessPolicy'

const employee = { role: 'employee', capabilities: ['pmo.tasks.read', 'pmo.projects.read', 'meetings.read', 'hr.employees.read', 'hr.departments.read', 'documents.items.read'] }
const admin = { role: 'admin', capabilities: [...employee.capabilities, 'access.users.read', 'access.roles.read', 'access.audit.read', 'settings.branding.manage'] }
const full = { role: 'admin', capabilities: ['liwan.internal', 'pmo.projects.read', 'pmo.projects.create', 'pmo.tasks.read', 'meetings.read', 'meetings.create', 'hr.employees.read', 'hr.departments.read', 'documents.items.read', 'pmo.settings.manage', 'access.users.read', 'access.roles.read', 'access.audit.read'] }

describe('capability-based navigation', () => {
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
    expect(paths).toContain('/settings/company#branding')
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
    expect(nav.find(item => item.to === '/settings/company#branding')?.shortcut).toBe('i')
  })
})

describe('subscription navigation', () => {
  const settingsAdmin = { role: 'admin', capabilities: ['settings.branding.manage', 'access.users.read'] }
  it('is shown to settings readers only when the customer commercial flag is on', () => {
    expect(useNav(settingsAdmin).map(i => i.to)).not.toContain('/subscription')
    vi.stubGlobal('useRuntimeConfig', () => ({ public: { customerCommercialEnabled: true } }))
    try {
      const nav = useNav(settingsAdmin)
      expect(nav.find(i => i.to === '/subscription')).toMatchObject({ group: 'settings', module: 'settings', labelKey: 'settings.sections.billing.package' })
      expect(useNav({ role: 'employee', capabilities: ['pmo.tasks.read'] }).map(i => i.to)).not.toContain('/subscription')
      expect(nav.map(i => i.to)).not.toContain('/settings/billing')
      const shortcuts = nav.map(i => i.shortcut).filter(Boolean)
      expect(new Set(shortcuts).size).toBe(shortcuts.length)
      expect(activeShellModule('/subscription/invoices/1')).toBe('settings')
    } finally { vi.unstubAllGlobals() }
  })
  it('keeps the reads in a branch session and drops every purchase step', () => {
    vi.stubGlobal('useRuntimeConfig', () => ({ public: { customerCommercialEnabled: true } }))
    try {
      const branch = { ...settingsAdmin, is_root_company: false }
      const root = useNav({ ...settingsAdmin, is_root_company: true }).map(i => i.to)
      const paths = useNav(branch).map(i => i.to)
      // The root company buys; the branch reads the plan, its invoices and its branches, and quotes branch changes.
      expect(root).toEqual(expect.arrayContaining(['/subscription', '/subscription/change', '/subscription/branches']))
      expect(paths).toEqual(expect.arrayContaining(['/subscription', '/subscription/status', '/subscription/branches']))
      expect(paths).not.toContain('/subscription/change')
    } finally { vi.unstubAllGlobals() }
  })
  it('gives vendor support the reads and no purchase step, in the root company too', () => {
    vi.stubGlobal('useRuntimeConfig', () => ({ public: { customerCommercialEnabled: true } }))
    try {
      const paths = useNav({ ...settingsAdmin, role: 'vendor', is_root_company: true }).map(i => i.to)
      expect(paths).toEqual(expect.arrayContaining(['/subscription', '/subscription/status', '/subscription/branches', '/subscription/invoices']))
      expect(paths).not.toContain('/subscription/change')
    } finally { vi.unstubAllGlobals() }
  })
})

describe('contextual module links', () => {
  it('keeps a settings page whose only open part serves a second right', () => {
    // A templates-only manager reaches the inbox settings through the channels card's second capability; the page
    // link must name the capability it holds, or the sidebar drops the page it just admitted.
    const templatesManager = { capabilities: ['inbox.templates.manage'] }
    const links = contextLinksForModule('settings', templatesManager, '/settings/apps/inbox')
    expect(links.map(link => link.id)).toContain('settings-inbox')
    expect(links.find(link => link.id === 'settings-inbox')?.capability).toBe('inbox.templates.manage')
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
    const open = contextLinksForModule('inbox', withFeatures(['inbox.enabled', 'inbox.templates', 'inbox.flows']))
    expect(open.map(link => link.id)).toEqual(['inbox-templates', 'inbox-flows'])
    const closed = contextLinksForModule('inbox', withFeatures(['inbox.enabled']))
    expect(closed.map(link => link.id)).toEqual([])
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

  it('lists the fixed settings pages on top and the open page\'s parts under its heading', () => {
    expect(contextLinksForModule('settings', employee)).toEqual([])
    const ids = (identity: typeof admin, path?: string) => contextLinksForModule('settings', identity, path).map(link => link.id)
    expect(ids(admin)).toEqual(['settings-company', 'settings-team'])
    expect(ids(admin, '/settings/team/roles/3')).toEqual(['settings-company', 'settings-team', 'users', 'roles', 'access-policy', 'support-access', 'access-log'])
    expect(ids(admin, '/settings/company')).toEqual(['settings-company', 'settings-team', 'branding'])
    expect(ids({ ...admin, capabilities: [...admin.capabilities, 'settings.company.read'] }, '/settings/company#contact')).toEqual(['settings-company', 'settings-team', 'profile', 'address', 'contact', 'tax', 'branding'])
    const taxSection = { capabilities: ['settings.company.read'], platform: { readable_features: ['company_tax.enabled'], writable_features: ['company_tax.enabled'] } }
    expect(contextLinksForModule('settings', taxSection, '/settings/company').map(link => link.id)).toContain('tax')
    // The sub-list link carries the part's feature, so the filter re-checks it rather than trusting the page list.
    expect(contextLinksForModule('settings', taxSection, '/settings/company').find(link => link.id === 'tax')?.feature).toBe('company_tax.enabled')
    // The settings palette/search item is gated the same way: the part carries its feature into the nav item too.
    expect(useNav(taxSection).map(item => item.to)).toContain('/settings/company#tax')
    const noTaxSection = { capabilities: ['settings.company.read'], platform: { readable_features: [], writable_features: [] } }
    expect(useNav(noTaxSection).map(item => item.to)).not.toContain('/settings/company#tax')
    expect(contextLinksForModule('settings', noTaxSection, '/settings/company').map(link => link.id)).not.toContain('tax')
    const open = contextLinksForModule('settings', admin, '/settings/team/users').filter(link => link.section)
    expect(open.every(link => link.section === 'settings.sections.team.title')).toBe(true)
    // The page link opens its first part; the page is active through its prefix, not its own path.
    expect(contextLinksForModule('settings', admin).find(link => link.id === 'settings-team')).toMatchObject({ to: '/settings/team', within: '/settings/team' })
    expect(contextLinksForModule('settings', admin).find(link => link.id === 'settings-company')).toMatchObject({ to: '/settings/company', within: '/settings/company' })
  })
  it('scrolls a card of the open page, and a card with a full list page stays lit there', () => {
    const company = { capabilities: ['settings.company.read', 'settings.branding.manage', 'access.users.read'] }
    const links = contextLinksForModule('settings', company, '/settings/company')
    expect(links.find(link => link.id === 'contact')).toMatchObject({ to: { path: '/settings/company', hash: '#contact' }, section: 'settings.sections.company.title' })
    expect(contextLinksForModule('settings', company, '/settings/team').find(link => link.id === 'users')).toMatchObject({ to: { path: '/settings/team', hash: '#users' }, within: '/settings/team/users' })
  })
  it('hides the sub-list of a page with tabs, and keeps its top link', () => {
    const crmAdmin = { capabilities: ['crm.settings.read'] }
    const links = contextLinksForModule('settings', crmAdmin, '/settings/apps/crm')
    expect(links.map(link => link.id)).toEqual(['settings-crm'])
    expect(links.find(link => link.id === 'settings-crm')).toMatchObject({ within: '/settings/apps/crm' })
    // Another page keeps its sub-list, and a tab page's palette links still name their tab.
    expect(contextLinksForModule('settings', admin, '/settings/company')).toContainEqual(expect.objectContaining({ id: 'branding' }))
    expect(useNav(crmAdmin).find(item => item.to === '/settings/apps/crm?tab=workflow#sources')).toMatchObject({ group: 'settings', module: 'settings' })
  })
  it('lists one link per application under the Applications heading, gated by capability and feature', () => {
    const pmoAdmin = { capabilities: ['pmo.settings.manage', 'operations.processes.manage'] }
    const apps = (identity: typeof pmoAdmin, path: string) => contextLinksForModule('settings', identity, path)
    // Projects uses tabs for its cards, so only its top link appears in the sidebar.
    expect(apps(pmoAdmin, '/settings/apps/projects').map(link => link.id)).toEqual(['settings-projects', 'settings-operations'])
    expect(apps(pmoAdmin, '/settings/apps/projects').filter(link => link.group).map(link => link.group)).toEqual(['settings.sections.apps.title', 'settings.sections.apps.title'])
    expect(apps(pmoAdmin, '/settings/apps/operations/processes').map(link => link.id)).toEqual(['settings-projects', 'settings-operations', 'processes'])
    const baseOperations = { ...pmoAdmin, platform: { readable_features: ['pmo.enabled'], writable_features: ['pmo.enabled'] } }
    expect(apps(baseOperations, '/settings/apps/projects').map(link => link.id)).toEqual(['settings-projects', 'settings-operations'])
    expect(visibleSettingsPages(pmoAdmin).map(({ page }) => page.id)).toEqual(['projects', 'operations'])
    expect(contextLinksForModule('projects', full).map(link => link.id).at(-1)).not.toBe('project-settings')
    expect(contextLinksForModule('projects', employee).map(link => link.id)).not.toContain('project-settings')
  })
  it('places all core settings (company, team, system, integrations, billing) before app settings in the sidebar', () => {
    vi.stubGlobal('useRuntimeConfig', () => ({ public: { customerCommercialEnabled: true } }))
    try {
      const fullSettings = {
        role: 'admin',
        is_root_company: true,
        capabilities: ['settings.company.read', 'access.users.read', 'settings.maintenance.manage', 'integrations.read', 'pmo.settings.manage', 'hr.leave.config'],
      }
      const links = contextLinksForModule('settings', fullSettings, '/settings/apps/projects')
      expect(links.map(link => link.id)).toEqual(['settings-company', 'settings-team', 'settings-system', 'settings-integrations', 'settings-billing', 'settings-projects', 'settings-hr'])
      expect(links.filter(link => !link.group).map(link => link.id)).toEqual(['settings-company', 'settings-team', 'settings-system', 'settings-integrations', 'settings-billing'])
      expect(links.filter(link => link.group === 'settings.sections.apps.title').map(link => link.id)).toEqual(['settings-projects', 'settings-hr'])
    } finally { vi.unstubAllGlobals() }
  })
  it('lists system settings with the server icon and parts in page order (storage, maintenance, export)', () => {
    const systemAdmin = {
      role: 'admin',
      is_root_company: true,
      capabilities: ['settings.company.manage', 'settings.maintenance.manage', 'tenant.export'],
    }
    const links = contextLinksForModule('settings', systemAdmin, '/settings/system')
    expect(links.find(link => link.id === 'settings-system')?.icon).toBe('i-lucide-server')
    expect(links.filter(link => link.section === 'settings.sections.system.title').map(link => link.id)).toEqual(['storage', 'maintenance', 'export'])
  })
  it('lists the subscription pages in the settings sidebar only where the commercial flag is on', () => {
    // The settings administrator in the root company: only an explicit `is_root_company: true` buys (owner decision 2026-11-29).
    const settingsAdmin = { role: 'admin', capabilities: ['settings.branding.manage'], is_root_company: true }
    expect(contextLinksForModule('settings', settingsAdmin, '/subscription').map(link => link.id)).not.toContain('settings-billing')
    vi.stubGlobal('useRuntimeConfig', () => ({ public: { customerCommercialEnabled: true } }))
    try {
      const links = contextLinksForModule('settings', settingsAdmin, '/subscription/status')
      expect(links.map(link => link.id)).toEqual(['settings-company', 'settings-billing', 'subscription', 'subscription-change', 'subscription-status', 'subscription-branches', 'subscription-invoices'])
      expect(links.find(link => link.id === 'subscription')).toMatchObject({ exact: true, section: 'settings.sections.billing.title' })
      expect(links.find(link => link.id === 'subscription-status')?.exact).toBeUndefined()
      expect(activeShellModule('/subscription/invoices')).toBe('settings')
    } finally { vi.unstubAllGlobals() }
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
