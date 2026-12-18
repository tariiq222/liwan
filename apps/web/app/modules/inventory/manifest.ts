import type { AppManifest } from '../types'

const manifest: AppManifest = {
  id: 'inventory',
  feature: 'inventory.enabled',
  routePrefixes: ['/inventory'],
  rail: [{ id: 'inventory', labelKey: 'inventory.title', icon: 'i-lucide-layout-grid', to: '/inventory', order: 120 }],
  nav: [
    { to: '/inventory', labelKey: 'inventory.nav.records', icon: 'i-lucide-layout-grid', shortcut: '0', capability: 'inventory.records.read' },
  ],
  appCard: { category: 'team', plan: 'addon' },
  contextLinks: () => [
    { id: 'inventory-records', labelKey: 'inventory.nav.records', icon: 'i-lucide-layout-grid', to: '/inventory', capability: 'inventory.records.read' },
  ],
  landing: [{ path: '/inventory', capability: 'inventory.records.read' }],
  routeCapabilities: [{ pattern: /^\/inventory(?:\/|$)/, capability: 'inventory.records.read' }],
}
export default manifest
