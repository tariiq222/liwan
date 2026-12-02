import { AppointmentBookingListSchema } from '@liwan/contracts'
import { localIsoDay } from '@liwan/ui/app/utils/formatDate'
import { normalizedPath } from '../../utils/routePath'
import type { AppSearchApi, AppSidebarMenu, AppSidebarRoute } from '../types'

const onPath = (route: AppSidebarRoute, path: string) => normalizedPath(route.path) === path
const underPath = (route: AppSidebarRoute, prefix: string) => {
  const path = normalizedPath(route.path)
  return path === prefix || path.startsWith(`${prefix}/`)
}

/**
 * The appointments sidebar: pinned create action, the bookings list with today's booking total (limit=1),
 * calendar view, appointment types, bookable resources, and recently opened bookings.
 */
export const appointmentsSidebar: AppSidebarMenu = {
  create: 'appointments-new',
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
      async load(api: AppSearchApi) {
        const today = localIsoDay()
        const result = await api('/api/v1/appointments/bookings', {
          query: { from: today, to: today, limit: 1 },
          schema: AppointmentBookingListSchema,
        })
        return { 'appointments-bookings': result.total }
      },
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
