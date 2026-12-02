import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as formatDate from '@liwan/ui/app/utils/formatDate'
import * as safeReturnTo from '@liwan/ui/app/utils/safeReturnTo'
import * as statusTone from '@liwan/ui/app/utils/statusTone'
import * as useApi from '../../composables/useApi'
import * as appointmentKpis from '../appointmentKpis'
import {
  APPOINTMENT_KPI_KEYS,
  appointmentAttendanceOptions,
  appointmentHeroTone,
  appointmentKpiFilters,
  appointmentKpiLinks,
  appointmentListTiles,
  appointmentStateTone,
} from '../appointmentKpis'

const t = (key: string) => `t:${key}`

describe('appointment KPI filters and links', () => {
  it('builds limit=1 bookings query params scoped to the chosen day and optional type', () => {
    const plain = appointmentKpiFilters({ day: '2026-11-25' })
    expect(plain.total).toEqual({ from: '2026-11-25', to: '2026-11-25', limit: 1 })
    expect(plain.scheduled).toEqual({ from: '2026-11-25', to: '2026-11-25', state: 'scheduled', limit: 1 })
    expect(plain.confirmed).toEqual({ from: '2026-11-25', to: '2026-11-25', state: 'confirmed', limit: 1 })
    expect(plain.canceled).toEqual({ from: '2026-11-25', to: '2026-11-25', state: 'canceled', limit: 1 })

    const withType = appointmentKpiFilters({ day: '2026-11-25', type_id: 7 })
    expect(withType.total).toEqual({ from: '2026-11-25', to: '2026-11-25', type_id: 7, limit: 1 })
    expect(withType.confirmed).toEqual({ from: '2026-11-25', to: '2026-11-25', type_id: 7, state: 'confirmed', limit: 1 })
  })

  it('builds links targeting the same day with each state and preserves type_id', () => {
    expect(appointmentKpiLinks({ day: '2026-11-25' })).toEqual({
      total: '/appointments?day=2026-11-25',
      scheduled: '/appointments?day=2026-11-25&state=scheduled',
      confirmed: '/appointments?day=2026-11-25&state=confirmed',
      canceled: '/appointments?day=2026-11-25&state=canceled',
    })
    expect(appointmentKpiLinks({ day: '2026-11-25', type_id: 3 })).toEqual({
      total: '/appointments?day=2026-11-25&type_id=3',
      scheduled: '/appointments?day=2026-11-25&type_id=3&state=scheduled',
      confirmed: '/appointments?day=2026-11-25&type_id=3&state=confirmed',
      canceled: '/appointments?day=2026-11-25&type_id=3&state=canceled',
    })
  })
})

describe('appointment KPI tiles and state tones', () => {
  it('renders counts or null when pending, and sets clearTo back to the unfiltered day', () => {
    const links = appointmentKpiLinks({ day: '2026-11-25', type_id: 2 })
    const tiles = appointmentListTiles({ total: 10, scheduled: 3, confirmed: undefined, canceled: 0 }, links, t)

    expect(tiles.map(tile => tile.id)).toEqual([...APPOINTMENT_KPI_KEYS])
    expect(tiles.map(tile => [tile.id, tile.value, tile.tone, tile.to, tile.clearTo])).toEqual([
      ['total', 10, 'neutral', '/appointments?day=2026-11-25&type_id=2', undefined],
      ['scheduled', 3, 'warning', '/appointments?day=2026-11-25&type_id=2&state=scheduled', '/appointments?day=2026-11-25&type_id=2'],
      ['confirmed', null, 'success', '/appointments?day=2026-11-25&type_id=2&state=confirmed', '/appointments?day=2026-11-25&type_id=2'],
      ['canceled', 0, 'neutral', '/appointments?day=2026-11-25&type_id=2&state=canceled', '/appointments?day=2026-11-25&type_id=2'],
    ])
    expect(tiles[0]?.label).toBe('t:appointments.kpi.total')
    expect(appointmentListTiles({ total: 4, scheduled: 0, confirmed: 2, canceled: 2 }, links, t)[3]?.tone).toBe('danger')
  })

  it('maps booking states to semantic badge and hero tones', () => {
    expect(appointmentStateTone('pending')).toBe('warning')
    expect(appointmentStateTone('scheduled')).toBe('info')
    expect(appointmentStateTone('confirmed')).toBe('success')
    expect(appointmentStateTone('canceled')).toBe('destructive')

    expect(appointmentHeroTone('pending')).toBe('warning')
    expect(appointmentHeroTone('scheduled')).toBe('info')
    expect(appointmentHeroTone('confirmed')).toBe('success')
    expect(appointmentHeroTone('canceled')).toBe('neutral')
  })
})

describe('appointmentAttendanceOptions & record actions', () => {
  it('matches backend ATTENDANCE_TRANSITIONS including no_show -> arrived late-arrival recovery', () => {
    expect(appointmentAttendanceOptions('confirmed', null)).toEqual(['arrived', 'no_show'])
    expect(appointmentAttendanceOptions('confirmed', 'arrived')).toEqual(['in_service', 'done'])
    expect(appointmentAttendanceOptions('confirmed', 'in_service')).toEqual(['done'])
    expect(appointmentAttendanceOptions('confirmed', 'no_show')).toEqual(['arrived'])
    expect(appointmentAttendanceOptions('confirmed', 'done')).toEqual([])
    expect(appointmentAttendanceOptions('scheduled', null)).toEqual([])
    expect(appointmentAttendanceOptions('canceled', null)).toEqual([])
  })

  it('offers Mark arrived on a confirmed no_show booking and hides invitation on a canceled booking', async () => {
    const pageFile = resolve(import.meta.dirname, '../../pages/appointments/[id].vue')
    const renderRecord = (overrides: Record<string, unknown>) => {
      const record = {
        id: 12,
        reference: 'APT-0012',
        state: 'confirmed',
        attendance: 'no_show',
        is_modifiable: true,
        start: '2026-11-25T10:00:00Z',
        type_name: 'استشارة',
        duration_minutes: 30,
        requester_name: 'منى العتيبي',
        requester: { name: 'منى العتيبي', phone: null, email: null },
        national_id: null,
        notes: null,
        visit_reason: null,
        cancel_reason: null,
        ...overrides,
      }
      return renderShared(pageFile, {}, {}, {
        stubs: {
          ...DEFAULT_STUBS,
          SharedRecordPage: Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', [slots.actions?.(), slots.default?.()]) }),
          SharedRowActions: Vue.defineComponent({
            props: { actions: { type: Array, default: () => [] } },
            setup: props => () => Vue.h('div', { 'data-testid': 'secondary-actions' }, (props.actions as Array<{ label: string }>).map(action => action.label).join('|')),
          }),
          SharedRecordHero: Vue.defineComponent({ setup: () => () => null }),
          SharedRecordSection: Vue.defineComponent({ setup: () => () => null }),
          SharedPropertiesPanel: Vue.defineComponent({ setup: () => () => null }),
          SharedPropertyRow: Vue.defineComponent({ setup: () => () => null }),
          SharedMetricTile: Vue.defineComponent({ setup: () => () => null }),
          SharedEmptyState: Vue.defineComponent({ setup: () => () => null }),
          SharedInlineConfirm: Vue.defineComponent({ setup: () => () => null }),
          SharedRecordNumber: Vue.defineComponent({ setup: () => () => null }),
          NuxtPage: Vue.defineComponent({ setup: () => () => null }),
        },
        globals: {
          useRoute: () => ({ path: '/appointments/12', params: { id: '12' }, query: {}, fullPath: '/appointments/12' }),
          useAccess: () => ({ can: () => true }),
          useToast: () => ({ add: () => {} }),
          useRecentRecords: () => ({ remember: () => {} }),
        },
        modules: {
          '@liwan/ui/app/utils/formatDate': formatDate,
          '@liwan/ui/app/utils/safeReturnTo': safeReturnTo,
          '@liwan/ui/app/utils/statusTone': statusTone,
          '@/composables/useApi': useApi,
          '@/utils/appointmentKpis': appointmentKpis,
          '@/composables/appointments/useAppointments': {
            useAppointmentBooking: () => ({ data: Vue.ref(record), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: () => {} }),
            useAppointmentBookingMutation: () => ({ mutateAsync: async () => ({}), isPending: Vue.ref(false) }),
          },
        },
      })
    }

    const noShowHtml = await renderRecord({ state: 'confirmed', attendance: 'no_show' })
    expect(noShowHtml).toContain('data-testid="appointments-attendance-arrived"')
    expect(noShowHtml).toContain('appointments.record.invitation')

    const canceledHtml = await renderRecord({ state: 'canceled', attendance: null })
    expect(canceledHtml).not.toContain('appointments.record.invitation')
    expect(canceledHtml).not.toContain('appointments.record.reschedule')
    expect(canceledHtml).not.toContain('appointments.record.cancel')
  })
})
