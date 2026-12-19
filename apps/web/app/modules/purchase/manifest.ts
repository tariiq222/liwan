import type { AppManifest } from '../types'

const manifest: AppManifest = {
  id: 'purchase',
  feature: 'purchase.enabled',
  routePrefixes: ['/purchase'],
  rail: [{ id: 'purchase', labelKey: 'purchase.title', icon: 'i-lucide-layout-grid', to: '/purchase', order: 130 }],
  nav: [
    { to: '/purchase', labelKey: 'purchase.nav.records', icon: 'i-lucide-layout-grid', shortcut: '0', capability: 'purchase.records.read' },
  ],
  appCard: { category: 'team', plan: 'addon' },
  contextLinks: () => [
    { id: 'purchase-records', labelKey: 'purchase.nav.records', icon: 'i-lucide-layout-grid', to: '/purchase', capability: 'purchase.records.read' },
  ],
  landing: [{ path: '/purchase', capability: 'purchase.records.read' }],
  routeCapabilities: [{ pattern: /^\/purchase(?:\/|$)/, capability: 'purchase.records.read' }],
}
export default manifest
