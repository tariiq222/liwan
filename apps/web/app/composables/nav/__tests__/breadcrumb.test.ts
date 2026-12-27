import { describe, expect, it } from 'vitest'
import { shellBreadcrumb } from '../breadcrumb'
import { shellModuleList } from '../shellModules'

const t = (key: string) => key
const fullRail = shellModuleList().map(({ id, to }) => ({ id, to }))

describe('shell breadcrumb', () => {
  it.each([
    ['/tasks', null, [{ label: 'nav.projects', to: '/projects' }]],
    ['/projects', null, [{ label: 'nav.projects' }]],
    ['/projects/5', 'الملخص', [{ label: 'nav.projects', to: '/projects' }, { label: 'الملخص' }]],
    ['/settings/team/roles', null, [{ label: 'nav.settings', to: '/settings' }, { label: 'settings.domains.team.title' }]],
    ['/settings/team', 'settings.domains.team.title', [{ label: 'nav.settings', to: '/settings' }]],
    ['/meetings/calendar', null, [{ label: 'nav.meetings', to: '/meetings' }]],
    ['/notifications', 'الإشعارات', []],
    ['/account/leave/7', 'إجازة', [{ label: 'nav.account', to: '/account' }]],
    ['/tasks', 'nav.tasks', [{ label: 'nav.projects', to: '/projects' }]],
    ['/settings/apps/projects', 'settings.domains.work-projects.title', [{ label: 'nav.settings', to: '/settings' }]],
    ['/projects', 'nav.projects', []],
    ['/notifications', null, []],
    ['/apps/finance', 'المالية', [{ label: 'nav.apps', to: '/' }, { label: 'المالية' }]],
  ] as const)('%s (page title %s)', (path, pageTitle, expected) => {
    expect(shellBreadcrumb({ path, pageTitle, t, rail: fullRail })).toEqual(expected)
  })

  it('never repeats the last label and never links the current page', () => {
    // Before the page registers its heading (server render, first paint) the section's own page already
    // omits the crumb its heading would repeat.
    const crumbs = shellBreadcrumb({ path: '/tasks', pageTitle: null, t, rail: fullRail })
    expect(crumbs.map(crumb => crumb.label)).toEqual(['nav.projects'])
    expect(crumbs.filter(crumb => crumb.label === 'nav.tasks')).toHaveLength(0)
    // With the page heading known, a list page drops the crumb that would repeat it.
    expect(shellBreadcrumb({ path: '/tasks', pageTitle: 'nav.tasks', t, rail: fullRail }).map(crumb => crumb.label)).toEqual(['nav.projects'])
  })

  it('links a module to the visible rail target, not the static module target', () => {
    const rail = fullRail.map(item => item.id === 'settings' ? { ...item, to: '/settings/company' } : item)
    expect(shellBreadcrumb({ path: '/settings/team/roles', pageTitle: 'دور', t, rail })).toEqual([{ label: 'nav.settings', to: '/settings/company' }, { label: 'settings.domains.team.title', to: '/settings/team' }, { label: 'دور' }])
  })

  it('shows no trail on the account page, which is reached from the header menu', () => {
    expect(shellBreadcrumb({ path: '/account', pageTitle: 'الحساب', t, rail: fullRail })).toEqual([])
  })

  it('keeps the module label without a link when the rail hides the module', () => {
    const rail = fullRail.filter(item => item.id !== 'settings')
    const hidden = shellBreadcrumb({ path: '/settings/company', pageTitle: 'هوية', t, rail })
    expect(hidden).toEqual([{ label: 'nav.settings' }, { label: 'settings.domains.company.title', to: '/settings/company' }, { label: 'هوية' }])
    expect('to' in hidden[0]!).toBe(false)
    expect(shellBreadcrumb({ path: '/settings/company', pageTitle: null, t, rail })).toEqual([{ label: 'nav.settings' }])
  })

  it('uses a single-app title for a paired settings domain when only one app is visible, and the domain title otherwise', () => {
    const projectsOnly = {
      capabilities: ['pmo.settings.manage'],
      platform: { readable_features: ['pmo.enabled'], writable_features: ['pmo.enabled'] },
    }
    const projectsAndMeetings = {
      capabilities: ['pmo.settings.manage', 'meetings.settings.manage'],
      platform: { readable_features: ['pmo.enabled', 'meetings.enabled'], writable_features: ['pmo.enabled', 'meetings.enabled'] },
    }

    expect(shellBreadcrumb({ path: '/settings/apps/projects', pageTitle: 'nav.projects', t, rail: fullRail, identity: projectsOnly })).toEqual([
      { label: 'nav.settings', to: '/settings' },
    ])
    expect(shellBreadcrumb({ path: '/settings/apps/projects/catalogs', pageTitle: 'التصنيفات', t, rail: fullRail, identity: projectsOnly })).toEqual([
      { label: 'nav.settings', to: '/settings' },
      { label: 'nav.projects', to: '/settings/apps/projects' },
      { label: 'التصنيفات' },
    ])
    expect(shellBreadcrumb({ path: '/settings/apps/projects/catalogs', pageTitle: 'التصنيفات', t, rail: fullRail, identity: projectsAndMeetings })).toEqual([
      { label: 'nav.settings', to: '/settings' },
      { label: 'settings.domains.work-projects.title', to: '/settings/apps/projects' },
      { label: 'التصنيفات' },
    ])
  })

  it('drops the link on an unreachable ancestor section crumb while keeping it when reachable', () => {
    const features = ['inbox.enabled', 'inbox.flows']
    const platform = { readable_features: features, writable_features: features }
    const reader = { capabilities: ['inbox.conversations.read'], platform }
    const flowsManager = { capabilities: ['inbox.conversations.read', 'inbox.flows.manage'], platform }

    expect(shellBreadcrumb({ path: '/inbox/flows/1', pageTitle: 'إجابات النموذج', t, rail: fullRail, identity: reader })).toEqual([
      { label: 'inbox.title', to: '/inbox' },
      { label: 'inbox.flows.title' },
      { label: 'إجابات النموذج' },
    ])
    expect(shellBreadcrumb({ path: '/inbox/flows/1', pageTitle: 'إجابات النموذج', t, rail: fullRail, identity: flowsManager })).toEqual([
      { label: 'inbox.title', to: '/inbox' },
      { label: 'inbox.flows.title', to: '/inbox/flows' },
      { label: 'إجابات النموذج' },
    ])
  })
})
