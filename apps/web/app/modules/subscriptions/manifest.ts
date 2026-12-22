import type { AppManifest } from '../types'

const manifest: AppManifest = {
  id: 'subscriptions',
  feature: 'subscriptions.enabled',
  routePrefixes: ['/subscriptions'],
  rail: [{ id: 'subscriptions', labelKey: 'subscriptions.title', icon: 'i-lucide-layout-grid', to: '/subscriptions', order: 140 }],
  nav: [
    { to: '/subscriptions', labelKey: 'subscriptions.nav.records', icon: 'i-lucide-layout-grid', shortcut: '0', capability: 'subscriptions.records.read' },
  ],
  appCard: { category: 'team', plan: 'addon' },
  contextLinks: () => [
    { id: 'subscriptions-records', labelKey: 'subscriptions.nav.records', icon: 'i-lucide-layout-grid', to: '/subscriptions', capability: 'subscriptions.records.read' },
  ],
  landing: [{ path: '/subscriptions', capability: 'subscriptions.records.read' }],
  routeCapabilities: [{ pattern: /^\/subscriptions(?:\/|$)/, capability: 'subscriptions.records.read' }],
}
export default manifest
