import type { AppManifest } from '../types'

// Purchasing: purchase orders from draft to one-step receiving. The tenant buys it as its own application behind
// `purchase.enabled`. Reading is `purchase.orders.read`; writing an order is `purchase.orders.manage`; the record page
// shows only the moves the server reports in `order.actions`, so the approve and receive rights never gate a route here.
const READ = 'purchase.orders.read'
const MANAGE = 'purchase.orders.manage'

const manifest: AppManifest = {
  id: 'purchase',
  feature: 'purchase.enabled',
  routePrefixes: ['/purchase'],
  rail: [{ id: 'purchase', labelKey: 'purchase.title', icon: 'i-lucide-shopping-cart', to: '/purchase', order: 130 }],
  nav: [
    { to: '/purchase', labelKey: 'purchase.title', icon: 'i-lucide-shopping-cart', shortcut: '', capability: READ },
  ],
  appCard: { category: 'team', plan: 'addon' },
  // Every reader of the application reads its settings; changing them is `purchase.settings.manage` (the page says so).
  settings: {
    id: 'purchase', labelKey: 'purchase.title', icon: 'i-lucide-shopping-cart', to: '/settings/apps/purchase',
    domain: 'inventory-purchase', tint: 'amber',
    parts: [
      { id: 'approval', labelKey: 'purchaseSettings.approval.title', icon: 'i-lucide-stamp', capability: READ },
      { id: 'receipt', labelKey: 'purchaseSettings.receipt.title', icon: 'i-lucide-package-check', capability: READ },
    ],
  },
  contextLinks: () => [
    { id: 'new-purchase-order', labelKey: 'purchase.new', icon: 'i-lucide-plus', to: '/purchase/new', capability: MANAGE, pinned: true },
    { id: 'purchase-orders', labelKey: 'purchase.title', icon: 'i-lucide-shopping-cart', to: '/purchase', capability: READ },
  ],
  landing: [{ path: '/purchase', capability: READ }],
  commands: [{ id: 'purchase.new-order', labelKey: 'purchase.new', icon: 'i-lucide-shopping-cart', to: '/purchase/new', capability: MANAGE }],
  routeCapabilities: [
    { pattern: /^\/purchase\/new$/, capability: MANAGE },
    { pattern: /^\/purchase\/[^/]+\/edit$/, capability: MANAGE },
    { pattern: /^\/purchase(?:\/|$)/, capability: READ },
  ],
}
export default manifest
