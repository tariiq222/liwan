import type { AppManifest } from '../types'

// Payments is a shared service, not a rail application: it adds one page to Settings > Applications and nothing else.
// Its parts are the gateways (`payments.providers.manage`), the online-order settings (`payments.settings.manage`) and
// the online-order list with its records (`payments.orders.read`), which has pages of its own.
// The capabilities map to the `payments.enabled` feature (`<first segment>.enabled`). A tenant without the feature does
// not reach the page; one that may only read it (a demo, or an application that left the subscription) opens it and
// changes nothing (`opensReadOnly`).
const manifest: AppManifest = {
  id: 'payments',
  feature: 'payments.enabled',
  opensReadOnly: true,
  routePrefixes: [],
  rail: [],
  nav: [],
  routeCapabilities: [
    { pattern: /^\/settings\/apps\/payments\/buy-links(?:\/|$)/, capability: 'payments.links.manage', requiredCapabilities: ['payments.settings.manage'], feature: 'payments.buy_links' },
  ],
  settings: {
    id: 'payments', labelKey: 'payments.title', icon: 'i-lucide-credit-card', to: '/settings/apps/payments',
    domain: 'integrations', tint: 'amber',
    parts: [
      { id: 'providers', labelKey: 'payments.providers.title', icon: 'i-lucide-plug-zap', capability: 'payments.providers.manage' },
      { id: 'buy-links', labelKey: 'payments.buyLinks.title', icon: 'i-lucide-link', capability: 'payments.links.manage', feature: 'payments.buy_links', within: '/settings/apps/payments/buy-links', navTo: '/settings/apps/payments#buy-links' },
      { id: 'orders', labelKey: 'payments.orders.title', icon: 'i-lucide-shopping-cart', capability: 'payments.settings.manage' },
      { id: 'order-list', labelKey: 'payments.onlineOrders.title', icon: 'i-lucide-receipt-text', capability: 'payments.orders.read', to: '/settings/apps/payments/orders' },
    ],
  },
}
export default manifest
