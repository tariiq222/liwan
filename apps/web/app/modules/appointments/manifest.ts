import type { AppManifest } from '../types'
import { appointmentsSidebar } from './sidebar'

const manifest: AppManifest = {
  id: 'appointments',
  feature: 'appointments.enabled',
  routePrefixes: ['/appointments'],
  appCard: { category: 'sales', plan: 'addon', surface: 'lime' },
  rail: [{ id: 'appointments', labelKey: 'appointments.title', icon: 'i-lucide-calendar-clock', to: '/appointments', order: 80 }],
  nav: [
    { to: '/appointments', labelKey: 'appointments.nav.bookings', icon: 'i-lucide-calendar-clock', shortcut: 'd', capability: 'appointments.bookings.read' },
    { to: '/appointments/calendar', labelKey: 'appointments.nav.calendar', icon: 'i-lucide-calendar-days', shortcut: '', capability: 'appointments.bookings.read' },
    { to: '/appointments/types', labelKey: 'appointments.nav.types', icon: 'i-lucide-layers', shortcut: '', capability: 'appointments.bookings.read' },
    { to: '/appointments/resources', labelKey: 'appointments.nav.resources', icon: 'i-lucide-door-open', shortcut: '', capability: 'appointments.bookings.read' },
  ],
  contextLinks: () => [
    { id: 'appointments-new', labelKey: 'appointments.list.new', icon: 'i-lucide-plus', to: '/appointments/new', capability: 'appointments.bookings.manage', pinned: true },
  ],
  sidebar: appointmentsSidebar,
  landing: [{ path: '/appointments', capability: 'appointments.bookings.read' }],
  settings: {
    id: 'appointments', labelKey: 'appointments.title', icon: 'i-lucide-calendar-cog', to: '/settings/apps/appointments',
    domain: 'telephony-appointments', tint: 'violet',
    parts: [
      { id: 'preset', labelKey: 'appointments.settings.preset.title', icon: 'i-lucide-wand-sparkles', capability: 'appointments.bookings.manage' },
      { id: 'booking', labelKey: 'appointments.settings.booking.title', icon: 'i-lucide-clock', capability: 'appointments.bookings.manage' },
      { id: 'requester', labelKey: 'appointments.settings.requester.title', icon: 'i-lucide-user-round-check', capability: 'appointments.bookings.manage' },
      { id: 'cancellation', labelKey: 'appointments.settings.cancellation.title', icon: 'i-lucide-calendar-x', capability: 'appointments.bookings.manage' },
      { id: 'cancel-reasons', labelKey: 'appointments.settings.cancelReasons.title', icon: 'i-lucide-list', capability: 'appointments.bookings.manage' },
    ],
  },
  routeCapabilities: [
    { pattern: /^\/appointments\/new$/, capability: 'appointments.bookings.manage' },
    { pattern: /^\/appointments\/types\/new$/, capability: 'appointments.bookings.manage' },
    { pattern: /^\/appointments\/types\/[^/]+\/edit$/, capability: 'appointments.bookings.manage' },
    { pattern: /^\/appointments\/resources\/new$/, capability: 'appointments.bookings.manage' },
    { pattern: /^\/appointments\/[^/]+\/edit$/, capability: 'appointments.bookings.manage' },
    { pattern: /^\/appointments(?:\/|$)/, capability: 'appointments.bookings.read' },
  ],
}
export default manifest
