import type { AppManifest } from '../types'

// Payments is a shared service, not a rail application: it adds one page to Settings > Applications and nothing else.
// Its parts are the gateways (`payments.providers.manage`) and the online-order settings (`payments.settings.manage`).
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
  settings: {
    id: 'payments', labelKey: 'payments.title', icon: 'i-lucide-credit-card', to: '/settings/apps/payments',
    domain: 'integrations', tint: 'amber',
    parts: [
      { id: 'providers', labelKey: 'payments.providers.title', icon: 'i-lucide-plug-zap', capability: 'payments.providers.manage' },
      { id: 'orders', labelKey: 'payments.orders.title', icon: 'i-lucide-shopping-cart', capability: 'payments.settings.manage' },
    ],
  },
}
export default manifest
