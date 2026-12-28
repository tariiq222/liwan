import { normalizedPath } from '../../utils/routePath'
import type { AppSidebarMenu, AppSidebarRoute } from '../types'

const onPath = (route: AppSidebarRoute, path: string) => normalizedPath(route.path) === path

/**
 * The operations sidebar: one flat level with capability-gated live totals
 * for mine (work), pending review, and monitoring. No recent-records section.
 */
export const operationsSidebar: AppSidebarMenu = {
  rows: [
    {
      id: 'operation-mine',
      labelKey: 'operations.nav.mine',
      icon: 'i-lucide-files',
      to: { path: '/operations' },
      capability: 'operations.requests.read',
      active: route => {
        const path = normalizedPath(route.path)
        return path === '/operations' || path === '/operations/new' || /^\/operations\/\d+(?:\/|$)/.test(path)
      },
    },
    {
      id: 'operation-pending',
      labelKey: 'operations.nav.pending',
      icon: 'i-lucide-list-checks',
      to: { path: '/operations/pending' },
      capability: 'operations.requests.read',
      active: route => onPath(route, '/operations/pending'),
    },
    {
      id: 'operation-monitoring',
      labelKey: 'operations.nav.monitoring',
      icon: 'i-lucide-eye',
      to: { path: '/operations/monitoring' },
      capability: 'operations.monitoring.read',
      active: route => onPath(route, '/operations/monitoring'),
    },
  ],
  counts: [
    {
      capability: 'operations.requests.read',
      queryKey: ['operations', 'requests', 'sidebar', 'counts', 'requests'],
      load: async (...args) => (await import('./sidebarLoaders')).loadRequestCounts(...args),
    },
    {
      capability: 'operations.monitoring.read',
      queryKey: ['operations', 'requests', 'sidebar', 'counts', 'monitoring'],
      load: async (...args) => (await import('./sidebarLoaders')).loadMonitoringCount(...args),
    },
  ],
}
