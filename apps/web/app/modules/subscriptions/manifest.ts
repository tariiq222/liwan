import { SubscriptionNoticeEventSchema } from '@liwan/contracts'
import type { AppManifest } from '../types'
import { subscriptionsSidebar } from './sidebar'

// Subscriptions: the seller's own record of what a customer's workspace is billed for: lines and prices, the founding period
// before the first billing day, the cycle, and how an unpaid period moves it to suspended and ended. The tenant buys it as its
// own application behind `subscriptions.enabled`. Writing is `subscriptions.manage`; settling by hand is
// `subscriptions.activate` and ending is `subscriptions.end`, each its own right. The record page shows only the moves the
// status allows.
const manifest: AppManifest = {
  id: 'subscriptions',
  feature: 'subscriptions.enabled',
  routePrefixes: ['/subscriptions'],
  sidebar: subscriptionsSidebar,
  appCard: { category: 'sales', plan: 'addon', surface: 'sand' },
  rail: [{ id: 'subscriptions', labelKey: 'subscriptions.title', icon: 'i-lucide-repeat', to: '/subscriptions', order: 140 }],
  nav: [
    { to: '/subscriptions', labelKey: 'subscriptions.title', icon: 'i-lucide-repeat', shortcut: '', capability: 'subscriptions.read' },
  ],
  settings: {
    id: 'subscriptions', labelKey: 'subscriptions.title', icon: 'i-lucide-repeat', to: '/settings/apps/subscriptions',
    domain: 'sales-customers', tint: 'blue',
    parts: [
      { id: 'defaults', labelKey: 'subscriptions.settings.defaults.title', icon: 'i-lucide-sliders-horizontal', capability: 'subscriptions.settings.manage' },
      { id: 'lifecycle', labelKey: 'subscriptions.settings.lifecycle.title', icon: 'i-lucide-timer', capability: 'subscriptions.settings.manage' },
      { id: 'notices', labelKey: 'subscriptions.settings.notices.title', icon: 'i-lucide-bell-ring', capability: 'subscriptions.settings.manage' },
    ],
  },
  contextLinks: () => [
    { id: 'new-subscription', labelKey: 'subscriptions.new', icon: 'i-lucide-plus', to: '/subscriptions/new', capability: 'subscriptions.manage', pinned: true },
    { id: 'subscriptions', labelKey: 'subscriptions.title', icon: 'i-lucide-repeat', to: '/subscriptions', capability: 'subscriptions.read' },
  ],
  landing: [{ path: '/subscriptions', capability: 'subscriptions.read' }],
  commands: [{ id: 'subscriptions.new-subscription', labelKey: 'subscriptions.new', icon: 'i-lucide-repeat', to: '/subscriptions/new', capability: 'subscriptions.manage' }],
  // A notice to the seller (a payment that needs a look, a clock that started or stopped) rings its salesperson; the row
  // opens the subscription and its wording is keyed on the event.
  bell: {
    capabilities: ['subscriptions.read'],
    kinds: [{
      kind: 'subscriptions.notice',
      href: row => (typeof row.subscription_id === 'number' ? `/subscriptions/${row.subscription_id}` : null),
      title: (row, t) => {
        const event = SubscriptionNoticeEventSchema.safeParse(row.event)
        return event.success ? `${t(`subscriptions.bell.${event.data}`)} ${String(row.title)}` : String(row.title)
      },
    }],
  },
  routeCapabilities: [
    { pattern: /^\/subscriptions\/new$/, capability: 'subscriptions.manage' },
    { pattern: /^\/subscriptions(?:\/|$)/, capability: 'subscriptions.read' },
  ],
}
export default manifest
