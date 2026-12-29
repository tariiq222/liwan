import type { AppManifest } from '../types'

const manifest: AppManifest = {
  id: 'queue',
  feature: 'queue.enabled',
  routePrefixes: ['/queue'],
  rail: [{ id: 'queue', labelKey: 'queue.title', icon: 'i-lucide-layout-grid', to: '/queue', order: 160 }],
  nav: [
    { to: '/queue', labelKey: 'queue.nav.records', icon: 'i-lucide-layout-grid', shortcut: '', capability: 'queue.board.read' },
  ],
  appCard: { category: 'team', plan: 'addon' },
  contextLinks: () => [
    { id: 'queue-records', labelKey: 'queue.nav.records', icon: 'i-lucide-layout-grid', to: '/queue', capability: 'queue.board.read' },
  ],
  landing: [{ path: '/queue', capability: 'queue.board.read' }],
  routeCapabilities: [{ pattern: /^\/queue(?:\/|$)/, capability: 'queue.board.read' }],
}
export default manifest
