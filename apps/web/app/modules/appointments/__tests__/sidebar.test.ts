import { describe, expect, it, vi } from 'vitest'
import { localIsoDay } from '@liwan/ui/app/utils/formatDate'
import manifest from '../manifest'
import { appointmentsSidebar } from '../sidebar'
import type { AppSearchApi, AppSidebarRoute } from '../../types'

const route = (path: string, query: Record<string, unknown> = {}): AppSidebarRoute => ({ path, query })
const activeRows = (current: AppSidebarRoute) => appointmentsSidebar.rows.filter(item => item.active(current)).map(item => item.id)

describe('the appointments sidebar menu', () => {
  it('is wired into the manifest with flat rows and recent bookings', () => {
    expect(manifest.sidebar).toBe(appointmentsSidebar)
    expect(appointmentsSidebar.rows.map(item => [item.id, item.capability, item.to.path])).toEqual([
      ['appointments-bookings', 'appointments.bookings.read', '/appointments'],
      ['appointments-calendar', 'appointments.bookings.read', '/appointments/calendar'],
      ['appointments-types', 'appointments.bookings.read', '/appointments/types'],
      ['appointments-resources', 'appointments.bookings.read', '/appointments/resources'],
    ])
    expect(appointmentsSidebar.recent).toMatchObject({
      kind: 'appointment',
      titleKey: 'appointments.nav.recent',
      capability: 'appointments.bookings.read',
    })
    expect(appointmentsSidebar.recent!.to(15)).toBe('/appointments/15')
  })

  it('lights the matching row on bookings, calendar, types and resources, not on a booking record', () => {
    expect(activeRows(route('/appointments'))).toEqual(['appointments-bookings'])
    expect(activeRows(route('/appointments/', { day: '2026-11-25', state: 'confirmed' }))).toEqual(['appointments-bookings'])
    expect(activeRows(route('/appointments/new'))).toEqual(['appointments-bookings'])
    expect(activeRows(route('/appointments/calendar'))).toEqual(['appointments-calendar'])
    expect(activeRows(route('/appointments/types'))).toEqual(['appointments-types'])
    expect(activeRows(route('/appointments/types/new'))).toEqual(['appointments-types'])
    expect(activeRows(route('/appointments/types/4/edit'))).toEqual(['appointments-types'])
    expect(activeRows(route('/appointments/resources'))).toEqual(['appointments-resources'])
    expect(activeRows(route('/appointments/resources/new'))).toEqual(['appointments-resources'])
    expect(activeRows(route('/appointments/9'))).toEqual([])
  })

  it('loads today booking count with limit=1 under appointments.bookings.read', async () => {
    const api = vi.fn().mockResolvedValueOnce({ items: [], total: 8 })
    const loader = appointmentsSidebar.counts![0]!
    const today = localIsoDay()

    expect(loader.capability).toBe('appointments.bookings.read')
    expect(loader.queryKey.slice(0, 2)).toEqual(['appointments', 'bookings'])
    expect(await loader.load(api as unknown as AppSearchApi)).toEqual({ 'appointments-bookings': 8 })
    expect(api).toHaveBeenCalledWith('/api/v1/appointments/bookings', expect.objectContaining({
      query: { from: today, to: today, limit: 1 },
    }))
  })

  it('uses appointments.title in Settings and gates edit/types/resources create routes with manage capability', () => {
    expect(manifest.settings?.labelKey).toBe('appointments.title')
    expect(manifest.settings?.parts.map(part => [part.id, part.labelKey, part.capability])).toEqual([
      ['preset', 'appointments.settings.preset.title', 'appointments.bookings.manage'],
      ['booking', 'appointments.settings.booking.title', 'appointments.bookings.manage'],
      ['requester', 'appointments.settings.requester.title', 'appointments.bookings.manage'],
      ['cancellation', 'appointments.settings.cancellation.title', 'appointments.bookings.manage'],
      ['cancel-reasons', 'appointments.settings.cancelReasons.title', 'appointments.bookings.manage'],
    ])
    const capFor = (path: string) => manifest.routeCapabilities?.find(rule => rule.pattern.test(path))?.capability
    expect(capFor('/appointments/new')).toBe('appointments.bookings.manage')
    expect(capFor('/appointments/12/edit')).toBe('appointments.bookings.manage')
    expect(capFor('/appointments/types/new')).toBe('appointments.bookings.manage')
    expect(capFor('/appointments/types/5/edit')).toBe('appointments.bookings.manage')
    expect(capFor('/appointments/resources/new')).toBe('appointments.bookings.manage')
    expect(capFor('/appointments/calendar')).toBe('appointments.bookings.read')
    expect(capFor('/appointments/types')).toBe('appointments.bookings.read')
    expect(capFor('/appointments/resources')).toBe('appointments.bookings.read')
  })
})
