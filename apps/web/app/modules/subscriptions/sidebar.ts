import { normalizedPath } from '../../utils/routePath'
import type { AppSidebarMenu, AppSidebarRoute } from '../types'

const insidePath = (route: AppSidebarRoute, path: string) => {
  const current = normalizedPath(route.path)
  return current === path || current.startsWith(`${path}/`)
}

/**
 * The subscriptions sidebar: one row for the list, and its live server count loaded with `limit: 1` under the
 * `subscriptions` query-key root.
 */
export const subscriptionsSidebar: AppSidebarMenu = {
  rows: [
    {
      id: 'subscriptions', labelKey: 'subscriptions.title', icon: 'i-lucide-repeat', to: { path: '/subscriptions' },
      capability: 'subscriptions.read',
      active: route => insidePath(route, '/subscriptions'),
    },
  ],
  counts: [
    {
      capability: 'subscriptions.read',
      queryKey: ['subscriptions', 'list', 'sidebar'],
      load: api => import('./sidebarLoaders').then(module => module.loadSubscriptionCounts(api)),
    },
  ],
}
