import { ProjectChangeNotificationKindSchema, ProjectNotificationKindSchema, TaskNotificationKindSchema } from '@liwan/contracts'
import type { AppManifest } from '../types'
import { projectIdFromPath } from './projectRoutes'
import { projectPicker } from './recordPicker'
import { openTasksAttention, overdueTasksAttention, projectsAtRiskAttention } from './attention'
import { projectsSearch, tasksSearch } from './search'
import { projectsAppCard } from './appCard'
import { projectsSidebar } from './sidebar'

const manifest: AppManifest = {
  id: 'pmo',
  feature: 'pmo.enabled',
  routePrefixes: ['/projects', '/tasks'],
  appCard: projectsAppCard,
  sidebar: projectsSidebar,
  rail: [
    { id: 'projects', labelKey: 'nav.projects', icon: 'i-lucide-folder-kanban', to: '/projects', order: 20 },
  ],
  defaultRail: 'projects',
  nav: [
    { to: '/projects/dashboard', labelKey: 'nav.projectDashboard', icon: 'i-lucide-chart-no-axes-combined', shortcut: 'z', capability: 'pmo.projects.read', module: 'projects' },
    { to: '/projects', labelKey: 'nav.projects', icon: 'i-lucide-folder-kanban', shortcut: '2', goKey: 'p', capability: 'pmo.projects.read', module: 'projects' },
    { to: '/tasks', labelKey: 'nav.tasks', icon: 'i-lucide-check-square', shortcut: '1', goKey: 't', capability: 'pmo.tasks.read', module: 'projects' },
  ],
  // Shown for `home` and `projects`, including inside a project (2026-09-11). Project configuration lives under Settings > Apps.
  contextLinks: () => [
    { id: 'new-project', labelKey: 'nav.newProject', icon: 'i-lucide-plus', to: '/projects/new', capability: 'pmo.projects.create', pinned: true },
    { id: 'project-dashboard', labelKey: 'projects.dashboard.title', icon: 'i-lucide-chart-no-axes-combined', to: '/projects/dashboard', capability: 'pmo.projects.read' },
    { id: 'projects', labelKey: 'nav.projects', icon: 'i-lucide-folder-kanban', to: '/projects', capability: 'pmo.projects.read' },
    { id: 'tasks', labelKey: 'nav.tasks', icon: 'i-lucide-check-square', to: '/tasks', capability: 'pmo.tasks.read' },
  ],
  landing: [
    { path: '/projects/dashboard', capability: 'pmo.projects.read' },
    { path: '/tasks', capability: 'pmo.tasks.read' },
    { path: '/projects', capability: 'pmo.projects.read' },
  ],
  settings: {
    id: 'projects', labelKey: 'nav.projects', icon: 'i-lucide-folder-kanban', to: '/settings/apps/projects',
    domain: 'work-projects', tint: 'indigo',
    parts: [
      { id: 'project-creation', labelKey: 'settings.projects.creation.title', icon: 'i-lucide-circle-plus', capability: 'pmo.settings.manage' },
      { id: 'project-defaults', labelKey: 'settings.projects.defaults.title', icon: 'i-lucide-sliders-horizontal', capability: 'pmo.settings.manage' },
      { id: 'project-tools', labelKey: 'settings.projects.tools.title', icon: 'i-lucide-wrench', capability: 'pmo.settings.manage' },
      { id: 'project-approval', labelKey: 'settings.projects.governance.title', icon: 'i-lucide-shield-check', capability: 'pmo.settings.manage' },
      { id: 'project-finance', labelKey: 'settings.projects.finance.title', icon: 'i-lucide-coins', capability: 'pmo.settings.manage' },
      { id: 'project-change-categories', feature: 'pmo.change_control', labelKey: 'settings.projects.changeCategories.title', icon: 'i-lucide-tags', capability: 'pmo.settings.manage' },
      { id: 'project-reminders', labelKey: 'settings.projects.reminders.label', icon: 'i-lucide-bell-ring', capability: 'pmo.settings.manage' },
      { id: 'project-extensions', labelKey: 'settings.projects.extensions.title', icon: 'i-lucide-blocks', capability: 'pmo.settings.manage' },
      { id: 'catalogs', labelKey: 'settings.projects.catalogs.title', icon: 'i-lucide-list-tree', capability: 'pmo.settings.manage', within: '/settings/apps/projects/catalogs' },
    ],
    groups: [
      { id: 'basics', labelKey: 'settings.projects.groups.basics', parts: ['project-creation', 'project-defaults'] },
      { id: 'governance', labelKey: 'settings.projects.groups.governance', parts: ['project-tools', 'project-approval', 'project-finance', 'project-change-categories'] },
      { id: 'reminders', labelKey: 'settings.projects.groups.reminders', parts: ['project-reminders', 'project-extensions', 'catalogs'] },
    ],
  },
  recordListSources: [
    { pattern: /^\/projects\/[1-9]\d*\/meetings$/, capability: 'meetings.read' },
  ],
  routeCapabilities: [
    { pattern: /^\/projects\/[1-9]\d*\/meetings$/, capability: 'meetings.read', requiredCapabilities: ['pmo.projects.read'] },
    { pattern: /^\/projects\/[1-9]\d*\/changes(?:\/.*)?$/, capability: 'pmo.projects.read', feature: 'pmo.change_control' },
    { pattern: /^\/projects\/[1-9]\d*\/baselines(?:\/.*)?$/, capability: 'pmo.projects.read', feature: 'pmo.baselines' },
    { pattern: /^\/projects\/[1-9]\d*\/evm$/, capability: 'pmo.projects.read', feature: 'pmo.evm' },
    { pattern: /^\/projects\/[1-9]\d*\/documents$/, capability: 'documents.items.read', capabilityFeature: 'pmo.enabled', requiredCapabilities: ['pmo.projects.read'] },
    { pattern: /^\/tasks\/new$/, capability: 'pmo.tasks.create' },
    { pattern: /^\/projects\/[^/]+\/tasks\/new$/, capability: 'pmo.tasks.create' },
    { pattern: /^\/projects\/new$/, capability: 'pmo.projects.create' },
  ],
  bell: {
    capabilities: ['pmo.tasks.read', 'pmo.projects.read'],
    kinds: [
      ...TaskNotificationKindSchema.options.filter(kind => kind !== 'tasks.assigned').map(kind => ({ kind, href: (row: Record<string, unknown>) => `/tasks/${row.task_id}`, title: (row: Record<string, unknown>) => String(row.task_name) })),
      ...ProjectNotificationKindSchema.options.map(kind => ({ kind, href: (row: Record<string, unknown>) => `/projects/${row.project_id}/charter`, title: (row: Record<string, unknown>) => String(row.project_name) })),
      ...ProjectChangeNotificationKindSchema.options.map(kind => ({ kind, href: (row: Record<string, unknown>) => `/projects/${row.project_id}/changes/${row.change_id}`, title: (row: Record<string, unknown>) => String(row.project_name) })),
      {
        kind: 'overdue_digest',
        href: row => `/notification-digests/${row.digest_id}`,
        title: (row, t) => t('tasks.digest.count', Number(row.overdue_count)),
      },
    ],
  },
  attention: [overdueTasksAttention, openTasksAttention, projectsAtRiskAttention],
  search: [projectsSearch, tasksSearch],
  recordPickers: [projectPicker],
  routeScopes: [{ kind: 'project', idFromPath: projectIdFromPath }],
  commands: [
    { id: 'pmo.new-project', labelKey: 'nav.newProject', icon: 'i-lucide-folder-kanban', to: '/projects/new', capability: 'pmo.projects.create' },
    { id: 'pmo.new-task', labelKey: 'tasks.new', icon: 'i-lucide-check-square', to: '/tasks/new', capability: 'pmo.tasks.create' },
  ],
  isNavActive(path, target) {
    if (target !== '/projects') return undefined
    if (path === '/projects/dashboard' || path.startsWith('/projects/dashboard/')) return false
    return undefined
  },
}
export default manifest
