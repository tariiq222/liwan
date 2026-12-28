import { normalizedPath } from '../../utils/routePath'
import type { AppSidebarMenu, AppSidebarRoute } from '../types'

const onPath = (route: AppSidebarRoute, path: string) => normalizedPath(route.path) === path
const underPath = (route: AppSidebarRoute, prefix: string) => {
  const path = normalizedPath(route.path)
  return path === prefix || path.startsWith(`${prefix}/`)
}

/**
 * The appointments sidebar: the bookings list with today's booking total (limit=1),
 * calendar view, appointment types, bookable resources, and recently opened bookings.
 */
export const appointmentsSidebar: AppSidebarMenu = {
  rows: [
    {
      id: 'appointments-bookings',
      labelKey: 'appointments.nav.bookings',
      icon: 'i-lucide-calendar-clock',
      to: { path: '/appointments' },
      capability: 'appointments.bookings.read',
      active: route => onPath(route, '/appointments') || onPath(route, '/appointments/new'),
    },
    {
      id: 'appointments-calendar',
      labelKey: 'appointments.nav.calendar',
      icon: 'i-lucide-calendar-days',
      to: { path: '/appointments/calendar' },
      capability: 'appointments.bookings.read',
      active: route => onPath(route, '/appointments/calendar'),
    },
    {
      id: 'appointments-types',
      labelKey: 'appointments.nav.types',
      icon: 'i-lucide-layers',
      to: { path: '/appointments/types' },
      capability: 'appointments.bookings.read',
      active: route => underPath(route, '/appointments/types'),
    },
    {
      id: 'appointments-resources',
      labelKey: 'appointments.nav.resources',
      icon: 'i-lucide-door-open',
      to: { path: '/appointments/resources' },
      capability: 'appointments.bookings.read',
      active: route => underPath(route, '/appointments/resources'),
    },
  ],
  counts: [
    {
      capability: 'appointments.bookings.read',
      queryKey: ['appointments', 'bookings', 'sidebar', 'counts'],
      load: api => import('./sidebarLoaders').then(module => module.loadAppointmentCounts(api)),
    },
  ],
  recent: {
    kind: 'appointment',
    titleKey: 'appointments.nav.recent',
    icon: 'i-lucide-calendar-clock',
    capability: 'appointments.bookings.read',
    to: id => `/appointments/${id}`,
  },
}
