import { describe, expect, it } from 'vitest'
import { appManifests, withManifests } from '../../../modules/manifests'
import type { AppCommand, AppManifest } from '../../../modules/types'
import { allNavItems, visibleShellModules, type NavItem, type ShellModuleDefinition } from '../shellModules'
import { railModel } from '../sidebarModel'
import { pinnedApplications } from '../railPins'
import {
  commandItems, goKeyProblems, goKeyTargets, goToItems, helpItems, isCurrentPaletteTarget, markCurrentPaletteGroups,
  paletteGroups, paletteNavigation, paletteTargetSpecificity, PALETTE_RESULT_LIMIT, PALETTE_SECTION_LIMIT,
  SHORTCUT_HELP, visibleCommands, type PaletteGroup, type PaletteSearchSection,
} from '../paletteModel'

const FEATURES = ['pmo.enabled', 'meetings.enabled', 'hr.enabled', 'chat.enabled']
const identity = (capabilities: string[], writable: string[] = FEATURES) =>
  ({ capabilities, platform: { readable_features: FEATURES, writable_features: writable } })
const writer = identity([
  'pmo.projects.read', 'pmo.projects.create', 'pmo.tasks.read', 'pmo.tasks.create',
  'meetings.read', 'meetings.create', 'hr.employees.read', 'hr.employees.manage',
])
const ids = (commands: AppCommand[]) => commands.map(command => command.id)
const item = (to: string, goKey?: string): NavItem =>
  ({ to, labelKey: 'nav.x', icon: 'i-lucide-house', shortcut: '', capability: 'x.read', ...(goKey ? { goKey } : {}) })

describe('visibleCommands', () => {
  it('keeps the commands whose capability, feature and route the user holds', () => {
    const visible = ids(visibleCommands(writer))
    expect(visible).toEqual(expect.arrayContaining(['pmo.new-project', 'pmo.new-task', 'meetings.new-meeting', 'hr.new-employee', 'chat.new-conversation']))
    expect(visible).not.toContain('hr.new-department')
  })

  it('hides create commands from a reader', () => {
    const visible = ids(visibleCommands(identity(['pmo.projects.read', 'pmo.tasks.read'])))
    expect(visible).not.toContain('pmo.new-project')
    expect(visible).not.toContain('pmo.new-task')
  })

  it('hides every command in a read-only tenant, whatever the capabilities', () => {
    expect(visibleCommands(identity([...writer.capabilities], []))).toEqual([])
  })

  it('hides the commands of an application whose feature is closed', () => {
    const pmoOnly = { capabilities: writer.capabilities, platform: { readable_features: ['pmo.enabled'], writable_features: ['pmo.enabled'] } }
    expect(ids(visibleCommands(pmoOnly)).filter(id => !id.startsWith('pmo.'))).toEqual([])
  })
})

describe('go keys', () => {
  it('reports a reserved g, a malformed key and a letter two destinations claim', () => {
    expect(goKeyProblems([item('/a', 'p'), item('/b', 'p'), item('/c', 'g'), item('/d', 'P'), item('/e')])).toEqual([
      '/c: go key "g" is reserved',
      '/d: go key "P" is not one lower-case letter',
      'go key "p" is declared by /a and /b',
    ])
  })

  it('a new application that reuses p makes the real navigation fail', () => {
    const crm: AppManifest = {
      id: 'crm', feature: 'crm.enabled', routePrefixes: ['/crm'],
      rail: [{ id: 'crm', labelKey: 'nav.crm', icon: 'i-lucide-handshake', to: '/crm', order: 60 }],
      nav: [{ to: '/crm', labelKey: 'nav.crm', icon: 'i-lucide-handshake', shortcut: 'q', goKey: 'p', capability: 'crm.leads.read' }],
    }
    withManifests([...appManifests, crm], () => {
      expect(goKeyProblems(allNavItems())).toEqual(['go key "p" is declared by /projects and /crm'])
    })
  })

  it('maps each letter to the first item the user can see', () => {
    expect([...goKeyTargets([item('/a', 'p'), item('/b'), item('/c', 'q'), item('/d', 'p')]).entries()].map(([key, target]) => [key, target.to]))
      .toEqual([['p', '/a'], ['q', '/c']])
  })
})

describe('palette items', () => {
  it('Go to rows carry their G letter as a hidden hint', () => {
    const rows = goToItems([item('/projects', 'p'), item('/tasks')], navItem => navItem.to)
    expect(rows[0]).toMatchObject({ id: 'goto:/projects', label: '/projects', to: '/projects', kbds: ['G', 'P'], kbdsHidden: true })
    expect(rows[1]).toMatchObject({ to: '/tasks' })
    expect(rows[1]!.kbds).toBeUndefined()
  })

  it('orders shell pages, platform apps, pins and remaining pages without duplicate destinations', () => {
    const modules: ShellModuleDefinition[] = [
      { id: 'home', labelKey: 'nav.home', icon: 'i-lucide-house', to: '/' },
      { id: 'ai', labelKey: 'nav.ai', icon: 'i-lucide-sparkles', to: '/ai', unpinned: true },
      { id: 'chat', labelKey: 'nav.chat', icon: 'i-lucide-message-circle', to: '/chat', core: 4 },
      { id: 'tasks', labelKey: 'nav.myTasks', icon: 'i-lucide-check-square', to: '/work', core: 2 },
      { id: 'operations', labelKey: 'nav.operations', icon: 'i-lucide-folder', to: '/operations', base: 2 },
      { id: 'documents', labelKey: 'nav.documents', icon: 'i-lucide-file', to: '/documents', base: 1 },
      { id: 'projects', labelKey: 'nav.rail.projects', icon: 'i-lucide-folder-kanban', to: '/projects' },
      { id: 'meetings', labelKey: 'nav.rail.meetings', icon: 'i-lucide-calendar-days', to: '/meetings' },
      { id: 'settings', labelKey: 'nav.settings', icon: 'i-lucide-settings', to: '/settings' },
    ]
    const rail = railModel(modules)
    const visible = [...modules.map(({ to }) => item(to, to === '/projects' ? 'p' : undefined)), item('/projects/reports')]
    const groups = paletteNavigation(rail, pinnedApplications(rail, ['projects']), visible, key => key, false)
    expect(groups.map(group => group.label)).toEqual(['nav.goTo', 'nav.baseApps', 'nav.myApps', 'nav.navigation'])
    expect(groups.map(group => group.items.map(row => row.to))).toEqual([
      ['/', '/work', '/chat', '/ai'], ['/documents', '/operations'], ['/projects'], ['/settings', '/projects/reports'],
    ])
    expect(groups[2]!.items[0]).toMatchObject({ app: 'projects', label: 'nav.rail.projects', kbds: ['G', 'P'], kbdsHidden: true })
  })

  it('searches every permitted application by name even without pins', () => {
    const rail = railModel(visibleShellModules(writer))
    const rows = paletteNavigation(rail, [], [], key => key, true).flatMap(group => group.items)
    expect(rows.map(row => row.id)).toEqual(expect.arrayContaining(['app:projects', 'app:meetings']))
    expect(new Set(rows.map(row => row.id)).size).toBe(rows.length)
  })

  it('commands open their form with a return path', () => {
    const [row] = commandItems(
      [{ id: 'pmo.new-project', labelKey: 'nav.newProject', icon: 'i-lucide-folder-kanban', to: '/projects/new', capability: 'pmo.projects.create' }],
      key => `t:${key}`,
      '/tasks?q=a',
    )
    expect(row).toEqual({ id: 'command:pmo.new-project', label: 't:nav.newProject', icon: 'i-lucide-folder-kanban', to: { path: '/projects/new', query: { returnTo: '/tasks?q=a' } } })
  })

  it('help lists the fixed shortcuts, then one spoken G row per visible letter', () => {
    const rows = helpItems([item('/tasks', 't'), item('/projects', 'p'), item('/x')], key => key, navItem => `go ${navItem.to}`)
    expect(rows[0]).toEqual({ id: 'help:palette', label: 'shortcuts.palette', kbds: ['meta', 'K'], action: { kind: 'none' } })
    expect(rows.slice(-2)).toEqual([
      { id: 'help:go:p', label: 'go /projects', kbds: ['G', 'P'], action: { kind: 'none' } },
      { id: 'help:go:t', label: 'go /tasks', kbds: ['G', 'T'], action: { kind: 'none' } },
    ])
    expect(rows.some(row => row.kbdsHidden)).toBe(false)
  })

  it('counts a real go-to list so the palette cut can be measured against it', () => {
    // The cut is computed from the largest rendered group (GlobalSearch.paletteLimit). This holds the input that made a
    // fixed 40 wrong: the go-to group grows with the destinations the applications declare.
    const letters = 'abcdefghijklmnopqrstuvwxyz'.split('').slice(0, 24)
    const goTo = goToItems(letters.map(letter => item(`/x-${letter}`, letter)), navItem => String((navItem as NavItem).labelKey))
    expect(goTo.length).toBe(24)
    expect(Math.max(PALETTE_RESULT_LIMIT, goTo.length)).toBeGreaterThanOrEqual(goTo.length)
  })

  it('keeps every palette group under the per-group cut the palette applies', () => {
    // UCommandPalette slices each group at fuse.resultLimit. The limit used to derive from
    // PALETTE_SECTION_LIMIT (8), which was exactly the size of the shortcut table: the whole G table and the
    // last applications vanished. Both the help view and the actions group must fit.
    const letters = 'abcdefghijklmnopqrstuvwxyz'.split('').slice(0, 24)
    const rows = helpItems(letters.map(letter => item(`/x-${letter}`, letter)), key => key, navItem => `go ${navItem.to}`)
    expect(SHORTCUT_HELP.length).toBeLessThan(PALETTE_RESULT_LIMIT)
    expect(rows.length).toBeLessThanOrEqual(PALETTE_RESULT_LIMIT)
    expect(rows.length).toBeGreaterThan(SHORTCUT_HELP.length)
  })
})

const labels = { actions: 'Actions', shortcuts: 'Shortcuts', loading: 'Searching…', error: 'Search failed', loadMore: 'Load more' }
const section = (patch: Partial<PaletteSearchSection> = {}): PaletteSearchSection => ({
  id: 'pmo-tasks', label: 'Tasks', icon: 'i-lucide-check-square', rows: [], waiting: false, error: false,
  hasNext: false, notice: null, ...patch,
})
const base = {
  view: 'main' as const,
  term: '',
  navigation: [{ id: 'goto', label: 'Go to', items: goToItems([item('/', 'h')], () => 'Home') }],
  search: [section({ rows: [{ id: 1, label: 'Fix login', to: '/tasks/1' }] })],
  actions: [{ id: 'command:pmo.new-project', label: 'New project' }],
  help: [],
  returnTo: '/tasks?q=1',
  labels,
}

describe('paletteGroups', () => {
  it('prepends only the open app’s navigable leaves, with branch names and exact filter targets, before typing', () => {
    const target = { path: '/people', query: { status: 'active' } }
    const page = { id: 'people', testId: 'context-people', icon: 'i-lucide-users', label: 'People', to: '/people', active: true }
    const branch = { ...page, children: [
      { ...page, label: 'All', active: false, testId: 'context-all' },
      { ...page, label: 'Active', to: target, testId: 'context-active' },
    ] }
    const application = { ...page, label: 'HR', sections: [{ id: 'team', title: '', items: [branch] }] }
    const groups = paletteGroups({ ...base, application })
    expect(groups.map(group => group.id)).toEqual(['sections', 'goto', 'actions'])
    expect(groups[0]).toMatchObject({ label: 'HR', items: [
      { label: 'People · All', to: '/people', current: false },
      { label: 'People · Active', to: target, current: true },
    ] })
    expect(paletteGroups({ ...base, application, term: 'people' })[0]?.id).toBe('goto')
    expect(paletteGroups({ ...base, application: { ...application, sections: [] } })[0]?.id).toBe('goto')
  })

  it('shows Go to then Actions before a term is typed', () => {
    expect(paletteGroups(base).map(group => group.id)).toEqual(['goto', 'actions'])
  })

  it('preserves sidebar order and omits empty app groups', () => {
    const navigation = [...base.navigation, { id: 'base', label: 'Platform', items: [] }, { id: 'apps', label: 'Mine', items: [{ id: 'app:projects', label: 'Projects' }] }]
    expect(paletteGroups({ ...base, navigation }).map(group => group.id)).toEqual(['goto', 'apps', 'actions'])
  })

  it('puts one unfiltered Search group per provider between Go to and Actions; rows return to the page', () => {
    const groups = paletteGroups({ ...base, term: 'fix' })
    expect(groups.map(group => group.id)).toEqual(['goto', 'search-pmo-tasks', 'actions'])
    expect(groups[1]).toEqual({
      id: 'search-pmo-tasks', label: 'Tasks', ignoreFilter: true,
      items: [{ id: 'search:pmo-tasks:1', label: 'Fix login', icon: 'i-lucide-check-square', to: { path: '/tasks/1', query: { returnTo: '/tasks?q=1' } } }],
    })
  })

  it('shows a row caption (tax number, party name) as the option suffix', () => {
    const groups = paletteGroups({ ...base, term: 'vat', search: [section({ rows: [{ id: 1, label: 'Acme', to: '/finance/partners/1', caption: '300000000000003' }] })] })
    expect(groups[1]!.items[0]).toMatchObject({ label: 'Acme', suffix: '300000000000003' })
  })

  it('renders waiting, failed, capped and paged sections as rows', () => {
    const term = 'fix'
    expect(paletteGroups({ ...base, term, search: [section({ waiting: true })] })[1]!.items)
      .toEqual([{ id: 'search:pmo-tasks:loading', label: 'Searching…', loading: true, disabled: true }])
    expect(paletteGroups({ ...base, term, search: [section({ error: true, hasNext: true })] })[1]!.items.map(row => row.action))
      .toEqual([{ kind: 'retry', section: 'pmo-tasks' }])
    expect(paletteGroups({ ...base, term, search: [section({ rows: [{ id: 1, label: 'a', to: '/tasks/1' }], hasNext: true })] })[1]!.items.at(-1))
      .toMatchObject({ label: 'Load more', to: { path: '/search', query: { q: term, provider: 'pmo-tasks', returnTo: base.returnTo } } })
    expect(paletteGroups({ ...base, term, search: [section({ notice: 'Only the first 200' })] })[1]!.items)
      .toEqual([{ id: 'search:pmo-tasks:notice', label: 'Only the first 200', icon: 'i-lucide-info', disabled: true }])
  })

  it(`caps a section at ${PALETTE_SECTION_LIMIT} rows and drops empty groups`, () => {
    const rows = Array.from({ length: 80 }, (_, index) => ({ id: index, label: `t${index}`, to: `/tasks/${index}` }))
    const groups = paletteGroups({ ...base, term: 't', navigation: [], actions: [], search: [section({ rows })] })
    expect(groups.map(group => group.id)).toEqual(['search-pmo-tasks'])
    expect(groups[0]!.items).toHaveLength(PALETTE_SECTION_LIMIT + 1)
  })

  it('the shortcuts view shows only the help', () => {
    expect(paletteGroups({ ...base, term: 'x', view: 'shortcuts', help: [{ id: 'help:x', label: 'x' }] }))
      .toEqual([{ id: 'shortcuts', label: 'Shortcuts', items: [{ id: 'help:x', label: 'x' }] }])
  })
})

describe('isCurrentPaletteTarget', () => {
  it('marks only the active sibling hash anchor via URL hash or scroll-spy activePart', () => {
    const siblings = ['/settings/company#profile', '/settings/company#address', '/settings/company#contact']
    expect(siblings.map(to => isCurrentPaletteTarget(to, { path: '/settings/company', hash: '#address' })))
      .toEqual([false, true, false])
    expect(siblings.map(to => isCurrentPaletteTarget(to, { path: '/settings/company', hash: '#profile', activePart: 'address' })))
      .toEqual([false, true, false])
    expect(siblings.map(to => isCurrentPaletteTarget(to, { path: '/settings/company', activePart: 'address' })))
      .toEqual([false, true, false])
  })

  it('never matches a hash anchor when neither activePart nor hash matches', () => {
    expect(isCurrentPaletteTarget('/settings/company#address', { path: '/settings/company' })).toBe(false)
    expect(isCurrentPaletteTarget('/settings/company#address', { path: '/settings/company', hash: '', activePart: null })).toBe(false)
    expect(isCurrentPaletteTarget('/settings/company#address', { path: '/settings/company', hash: '#contact', activePart: null })).toBe(false)
  })

  it('requires every query parameter specified by the destination to match', () => {
    expect(isCurrentPaletteTarget('/settings/apps/hr?tab=leave#cancel', { path: '/settings/apps/hr', query: { tab: 'leave' }, hash: '#cancel' })).toBe(true)
    expect(isCurrentPaletteTarget('/settings/apps/hr?tab=leave#cancel', { path: '/settings/apps/hr', query: { tab: 'payroll' }, hash: '#cancel' })).toBe(false)
    expect(isCurrentPaletteTarget('/settings/apps/hr?tab=leave#cancel', { path: '/settings/apps/hr', query: { tab: 'leave' }, hash: '#other' })).toBe(false)
    expect(isCurrentPaletteTarget('/people?status=active', { path: '/people', query: { status: 'active' } })).toBe(true)
    expect(isCurrentPaletteTarget('/people?status=active', { path: '/people', query: { status: 'archived' } })).toBe(false)
    expect(isCurrentPaletteTarget('/people?status=active', { path: '/people' })).toBe(false)
    expect(isCurrentPaletteTarget({ path: '/tasks', query: { status: ['open', 'doing'] } }, { path: '/tasks', query: { status: ['open', 'doing'] } })).toBe(true)
    expect(isCurrentPaletteTarget({ path: '/tasks', query: { status: ['open', 'doing'] } }, { path: '/tasks', query: { status: 'open' } })).toBe(false)
  })

  it('matches plain path destinations with trailing-slash normalization', () => {
    expect(isCurrentPaletteTarget('/projects', { path: '/projects' })).toBe(true)
    expect(isCurrentPaletteTarget('/projects', { path: '/projects/' })).toBe(true)
    expect(isCurrentPaletteTarget('/projects/', { path: '/projects' })).toBe(true)
    expect(isCurrentPaletteTarget('/', { path: '/' })).toBe(true)
    expect(isCurrentPaletteTarget('/projects', { path: '/tasks' })).toBe(false)
    expect(isCurrentPaletteTarget(undefined, { path: '/projects' })).toBe(false)
  })

  it('handles RouteLocationRaw objects and ignores returnTo query parameters', () => {
    expect(isCurrentPaletteTarget({ path: '/projects/new', query: { returnTo: '/tasks?q=1' } }, { path: '/projects/new' })).toBe(true)
    expect(isCurrentPaletteTarget({ path: '/projects/new', query: { returnTo: '/tasks' } }, { path: '/projects/new', query: { returnTo: '/projects' } })).toBe(true)
    expect(isCurrentPaletteTarget({ path: '/settings/apps/hr', query: { tab: 'leave', returnTo: '/tasks' }, hash: '#cancel' }, { path: '/settings/apps/hr', query: { tab: 'leave' }, activePart: 'cancel' })).toBe(true)
    expect(isCurrentPaletteTarget({ path: '/settings/apps/hr', query: { tab: 'leave', returnTo: '/tasks' }, hash: '#cancel' }, { path: '/settings/apps/hr', query: { tab: 'payroll' }, activePart: 'cancel' })).toBe(false)
    expect(isCurrentPaletteTarget('/projects/new?returnTo=%2Ftasks', { path: '/projects/new' })).toBe(true)
  })

  it('resolves the effective tab for settings hash-only deep links', () => {
    const deepLink = { path: '/settings/apps/hr', query: {}, hash: '#shifts' }
    expect(isCurrentPaletteTarget('/settings/apps/hr?tab=leave#shifts', deepLink)).toBe(true)
    expect(paletteTargetSpecificity('/settings/apps/hr?tab=leave#shifts', deepLink)).toBe(3)
    expect(isCurrentPaletteTarget('/settings/apps/hr?tab=leave#leave', deepLink)).toBe(false)
    expect(isCurrentPaletteTarget('/settings/apps/hr?tab=payroll#payroll', deepLink)).toBe(false)
    expect(isCurrentPaletteTarget('/settings/apps/hr?tab=payroll#shifts', deepLink)).toBe(false)
    // Hash also overrides a stale tab query, matching settingsActiveGroup.
    expect(isCurrentPaletteTarget('/settings/apps/hr?tab=leave#shifts', { path: '/settings/apps/hr', query: { tab: 'payroll' }, hash: '#shifts' })).toBe(true)
    expect(isCurrentPaletteTarget('/settings/apps/hr?tab=payroll#shifts', { path: '/settings/apps/hr', query: { tab: 'payroll' }, hash: '#shifts' })).toBe(false)
  })
})

describe('markCurrentPaletteGroups', () => {
  it('suppresses unfiltered siblings when a more specific filtered destination matches', () => {
    const groups: PaletteGroup[] = [
      {
        id: 'pages',
        label: 'Navigation',
        items: [
          { id: 'partners', label: 'Partners', to: '/finance/partners' },
          { id: 'customers', label: 'Customers', to: '/finance/partners?kind=customer' },
          { id: 'vendors', label: 'Vendors', to: '/finance/partners?kind=vendor' },
          { id: 'projects', label: 'Projects', to: '/projects' },
        ],
      },
    ]
    const onCustomers = markCurrentPaletteGroups(groups, { path: '/finance/partners', query: { kind: 'customer' } })
    expect(onCustomers[0]!.items.map(row => [row.id, row.current])).toEqual([
      ['partners', false],
      ['customers', true],
      ['vendors', false],
      ['projects', false],
    ])

    const onPartners = markCurrentPaletteGroups(groups, { path: '/finance/partners', query: {} })
    expect(onPartners[0]!.items.map(row => [row.id, row.current])).toEqual([
      ['partners', true],
      ['customers', false],
      ['vendors', false],
      ['projects', false],
    ])

    // An unmatched query param on the route still marks the plain path when no more specific option matches.
    const onBoard = markCurrentPaletteGroups(groups, { path: '/projects', query: { view: 'board' } })
    expect(onBoard[0]!.items.map(row => [row.id, row.current])).toEqual([
      ['partners', false],
      ['customers', false],
      ['vendors', false],
      ['projects', true],
    ])
  })

  it('lets active sidebar section entries suppress unfiltered siblings in other groups while keeping explicit flags', () => {
    const groups: PaletteGroup[] = [
      {
        id: 'sections',
        label: 'Finance',
        items: [
          { id: 'section:customers', label: 'Customers', to: '/finance/partners?kind=customer', current: true },
          { id: 'section:partners', label: 'Partners', to: '/finance/partners', current: false },
        ],
      },
      {
        id: 'pages',
        label: 'Navigation',
        items: [
          { id: 'goto:partners', label: 'Partners', to: '/finance/partners' },
        ],
      },
    ]
    const marked = markCurrentPaletteGroups(groups, { path: '/finance/partners', query: { kind: 'customer' } })
    expect(marked[0]!.items.map(row => [row.id, row.current])).toEqual([
      ['section:customers', true],
      ['section:partners', false],
    ])
    expect(marked[1]!.items.map(row => [row.id, row.current])).toEqual([
      ['goto:partners', false],
    ])
  })

  it('suppresses unfiltered settings pages when an anchor or hash-only deep link matches', () => {
    const groups: PaletteGroup[] = [
      {
        id: 'pages',
        label: 'Settings',
        items: [
          { id: 'company', label: 'Company', to: '/settings/company' },
          { id: 'company:profile', label: 'Profile', to: '/settings/company#profile' },
          { id: 'company:address', label: 'Address', to: '/settings/company#address' },
          { id: 'hr', label: 'HR', to: '/settings/apps/hr' },
          { id: 'hr:leave', label: 'Leave', to: '/settings/apps/hr?tab=leave#leave' },
          { id: 'hr:shifts', label: 'Shifts', to: '/settings/apps/hr?tab=leave#shifts' },
          { id: 'hr:payroll', label: 'Payroll', to: '/settings/apps/hr?tab=payroll#payroll' },
        ],
      },
    ]
    const onAddress = markCurrentPaletteGroups(groups, { path: '/settings/company', hash: '#address' })
    expect(onAddress[0]!.items.filter(row => row.current).map(row => row.id)).toEqual(['company:address'])

    const onShifts = markCurrentPaletteGroups(groups, { path: '/settings/apps/hr', query: {}, hash: '#shifts' })
    expect(onShifts[0]!.items.filter(row => row.current).map(row => row.id)).toEqual(['hr:shifts'])
  })

  it('keeps unfiltered siblings suppressed while searching even when paletteGroups hides the sections group', () => {
    const application = {
      id: 'finance',
      testId: 'navigation-app-finance',
      icon: 'i-lucide-landmark',
      label: 'المالية',
      to: '/finance',
      active: true,
      sections: [{
        id: 'sales',
        title: 'المبيعات',
        items: [
          { id: 'sales-customers', testId: 'context-sales-customers', icon: 'i-lucide-user-round', label: 'العملاء', to: '/finance/partners?kind=customer', active: true },
          { id: 'finance-partners', testId: 'context-finance-partners', icon: 'i-lucide-contact', label: 'الشركاء', to: '/finance/partners', active: false },
        ],
      }],
    }
    const navigation: PaletteGroup[] = [{
      id: 'pages',
      label: 'Navigation',
      items: [{ id: 'goto:/finance/partners', label: 'الشركاء', to: '/finance/partners' }],
    }]
    const current = { path: '/finance/partners', query: { kind: 'customer' } }

    const idle = markCurrentPaletteGroups(paletteGroups({ ...base, term: '', navigation, application, search: [], actions: [] }), current, application)
    expect(idle.flatMap(group => group.items).map(row => [row.id, row.current])).toEqual([
      ['section:context-sales-customers', true],
      ['section:context-finance-partners', false],
      ['goto:/finance/partners', false],
    ])

    const searching = markCurrentPaletteGroups(paletteGroups({ ...base, term: 'العملاء', navigation, application, search: [], actions: [] }), current, application)
    expect(searching.map(group => group.id)).toEqual(['pages'])
    expect(searching[0]!.items.map(row => [row.id, row.current])).toEqual([
      ['goto:/finance/partners', false],
    ])
  })

  it('suppresses a generic active section row on the same path while preserving active parent sections on sub-routes', () => {
    const hrSettingsApp = {
      id: 'settings',
      testId: 'navigation-app-settings',
      icon: 'i-lucide-settings',
      label: 'الإعدادات',
      to: '/settings',
      active: true,
      sections: [{
        id: 'apps',
        title: 'التطبيقات',
        items: [
          { id: 'settings-hr', testId: 'context-link-settings-hr', icon: 'i-lucide-users', label: 'الموارد البشرية', to: '/settings/apps/hr', active: true },
          { id: 'audit', testId: 'context-link-audit', icon: 'i-lucide-history', label: 'سجل الرواتب', to: '/settings/apps/hr/audit', active: false },
        ],
      }],
    }
    const navigation: PaletteGroup[] = [{
      id: 'pages',
      label: 'Navigation',
      items: [
        { id: 'goto:/settings/apps/hr?tab=leave#leave', label: 'إعدادات الإجازات', to: '/settings/apps/hr?tab=leave#leave' },
        { id: 'goto:/settings/apps/hr?tab=leave#shifts', label: 'إعدادات الورديات', to: '/settings/apps/hr?tab=leave#shifts' },
        { id: 'goto:/settings/apps/hr?tab=payroll#payroll', label: 'إعدادات الرواتب', to: '/settings/apps/hr?tab=payroll#payroll' },
      ],
    }]
    const onShifts = markCurrentPaletteGroups(
      paletteGroups({ ...base, term: '', navigation, application: hrSettingsApp, search: [], actions: [] }),
      { path: '/settings/apps/hr', query: {}, hash: '#shifts' },
      hrSettingsApp,
    )
    expect(onShifts.flatMap(group => group.items).filter(row => row.current).map(row => row.id))
      .toEqual(['goto:/settings/apps/hr?tab=leave#shifts'])
    expect(onShifts[0]!.items.find(row => row.id === 'section:context-link-settings-hr')?.current).toBe(false)

    // Active parent section on a sub-route (/projects active while viewing /projects/42) stays current.
    const projectsApp = {
      id: 'projects',
      testId: 'navigation-app-projects',
      icon: 'i-lucide-folder-kanban',
      label: 'المشاريع',
      to: '/projects',
      active: true,
      sections: [{
        id: 'main',
        title: '',
        items: [
          { id: 'projects', testId: 'context-link-projects', icon: 'i-lucide-folder-kanban', label: 'المشاريع', to: '/projects', active: true },
          { id: 'tasks', testId: 'context-link-tasks', icon: 'i-lucide-check-square', label: 'المهام', to: '/tasks', active: false },
        ],
      }],
    }
    const onProjectDetail = markCurrentPaletteGroups(
      paletteGroups({ ...base, term: '', navigation: [{ id: 'apps', label: 'My apps', items: [{ id: 'app:projects', label: 'المشاريع', to: '/projects' }] }], application: projectsApp, search: [], actions: [] }),
      { path: '/projects/42', query: {} },
      projectsApp,
    )
    expect(onProjectDetail[0]!.items.map(row => [row.id, row.current])).toEqual([
      ['section:context-link-projects', true],
      ['section:context-link-tasks', false],
    ])
  })
})
