import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as formatDate from '@liwan/ui/app/utils/formatDate'
import * as safeReturnTo from '@liwan/ui/app/utils/safeReturnTo'
import * as statusTone from '@liwan/ui/app/utils/statusTone'
import * as appointmentReasons from '../../composables/appointments/useAppointmentReasons'
import * as appointmentSettings from '../../composables/appointments/useAppointmentSettings'
import * as useApi from '../../composables/useApi'
import * as appointmentKpis from '../appointmentKpis'
import * as appointmentTime from '../appointmentTime'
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
    expect(appointmentAttendanceOptions('confirmed', null, { tracking: true, start: '2020-01-01T10:00:00Z' })).toEqual(['arrived', 'no_show'])
    expect(appointmentAttendanceOptions('confirmed', 'arrived', { tracking: true, start: '2020-01-01T10:00:00Z' })).toEqual(['in_service', 'done'])
    expect(appointmentAttendanceOptions('confirmed', 'in_service', { tracking: true, start: '2020-01-01T10:00:00Z' })).toEqual(['done'])
    expect(appointmentAttendanceOptions('confirmed', 'no_show', { tracking: true, start: '2020-01-01T10:00:00Z' })).toEqual(['arrived'])
    expect(appointmentAttendanceOptions('confirmed', 'done', { tracking: true, start: '2020-01-01T10:00:00Z' })).toEqual([])
    expect(appointmentAttendanceOptions('scheduled', null, { tracking: true, start: '2020-01-01T10:00:00Z' })).toEqual(['arrived', 'no_show'])
    expect(appointmentAttendanceOptions('canceled', null, { tracking: true, start: '2020-01-01T10:00:00Z' })).toEqual([])
  })

  it('allows scheduled attendance, respects tracking and hides no-show until start', () => {
    expect(appointmentAttendanceOptions('scheduled', null, { tracking: true, start: '2020-01-01T10:00:00Z' })).toEqual(['arrived', 'no_show'])
    expect(appointmentAttendanceOptions('confirmed', null, { tracking: false, start: '2020-01-01T10:00:00Z' })).toEqual([])
    expect(appointmentAttendanceOptions('confirmed', null, { tracking: true, start: '2099-01-01T10:00:00Z' })).toEqual(['arrived'])
  })

  const pageFile = resolve(import.meta.dirname, '../../pages/appointments/[id].vue')
  type Read = { data?: unknown; isError?: boolean }
  const answeredSettings: Read = { data: { cancel_reason_required: false, attendance_tracking: true } }
  const answeredReasons: Read = { data: { items: [], total: 0 } }
  const query = ({ data, isError = false }: Read) => () => ({
    data: Vue.ref(data), isError: Vue.ref(isError), error: Vue.ref(null), refetch: () => {},
  })
  const blank = Vue.defineComponent({ setup: () => () => null })
  const marker = (testId: string) => Vue.defineComponent({ setup: () => () => Vue.h('div', { 'data-testid': testId }) })
  // `openCancel` picks the cancel action while rendering, since a server render has no click to open the confirmation with.
  const renderRecord = (
    overrides: Record<string, unknown>,
    { openCancel = false, settings = answeredSettings, reasons = answeredReasons } = {},
  ) => {
    const record = {
      id: 12,
      reference: 'APT-0012',
      state: 'confirmed',
      attendance: 'no_show',
      is_modifiable: true,
      timezone: 'Asia/Riyadh',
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
        // The body renders after the actions, so it sees the confirmation the action menu stub opened.
        SharedRecordPage: Vue.defineComponent({
          setup: (_, { slots }) => () => Vue.h('div', [slots.summary?.(), slots.actions?.(), Vue.h(Vue.defineComponent({ setup: () => () => slots.default?.() }))]),
        }),
        SharedRowActions: Vue.defineComponent({
          props: { actions: { type: Array, default: () => [] } },
          setup: (props) => {
            const actions = props.actions as Array<{ label: string; onSelect?: () => void }>
            if (openCancel) actions.find(action => action.label === 'appointments.record.cancel')?.onSelect?.()
            return () => Vue.h('div', { 'data-testid': 'secondary-actions' }, actions.map(action => action.label).join('|'))
          },
        }),
        SharedRecordHero: Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', [slots.title?.()]) }),
        SharedRecordSection: Vue.defineComponent({ setup: () => () => null }),
        SharedPropertiesPanel: Vue.defineComponent({ setup: () => () => null }),
        SharedPropertyRow: Vue.defineComponent({ setup: () => () => null }),
        SharedMetricTile: Vue.defineComponent({ setup: () => () => null }),
        SharedEmptyState: Vue.defineComponent({ setup: () => () => null }),
        SharedInlineConfirm: Vue.defineComponent({
          props: { disabled: Boolean },
          setup: (props, { slots }) => () => Vue.h('div', { 'data-blocked': String(props.disabled) }, slots.default?.()),
        }),
        SharedLoadingSkeleton: marker('cancel-loading'),
        SharedErrorState: marker('cancel-failed'),
        UFormField: Vue.defineComponent({
          props: { required: Boolean },
          setup: props => () => Vue.h('div', { 'data-testid': props.required ? 'reason-required' : 'reason-optional' }),
        }),
        USelect: blank,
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
        '@/utils/appointmentTime': appointmentTime,
        '@/composables/appointments/useAppointmentReasons': { ...appointmentReasons, useAppointmentReasons: query(reasons) },
        '@/composables/appointments/useAppointmentSettings': { ...appointmentSettings, useAppointmentSettings: query(settings) },
        '@/composables/appointments/useAppointments': {
          useAppointmentBooking: () => ({ data: Vue.ref(record), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: () => {} }),
          useAppointmentBookingMutation: () => ({ mutateAsync: async () => ({}), isPending: Vue.ref(false) }),
        },
      },
    })
}

  it('shows the start in the booking zone, not the browser zone', async () => {
    const originalTimezone = process.env.TZ
    process.env.TZ = 'America/New_York'
    try {
      const html = await renderRecord({ start: '2026-12-28T03:00:00Z', timezone: 'Asia/Riyadh' })
      expect(html).toContain('28/12/2026 06:00')
      expect(html).not.toContain('27/12/2026')
    } finally {
      if (originalTimezone === undefined) delete process.env.TZ
      else process.env.TZ = originalTimezone
    }
  })

  it('offers Mark arrived on a confirmed no_show booking and hides invitation on a canceled booking', async () => {
    const noShowHtml = await renderRecord({ state: 'confirmed', attendance: 'no_show' })
    expect(noShowHtml).toContain('data-testid="appointments-attendance-arrived"')
    expect(noShowHtml).toContain('appointments.record.invitation')

    const canceledHtml = await renderRecord({ state: 'canceled', attendance: null })
    expect(canceledHtml).not.toContain('appointments.record.invitation')
    expect(canceledHtml).not.toContain('appointments.record.reschedule')
    expect(canceledHtml).not.toContain('appointments.record.cancel')
  })

  it('holds the cancel confirmation until the reads answer and a required reason is chosen', async () => {
    const open = (reads: { settings?: Read; reasons?: Read }) => renderRecord({ attendance: null }, { openCancel: true, ...reads })

    const loading = await open({ reasons: {} })
    expect(loading).toContain('data-blocked="true"')
    expect(loading).toContain('data-testid="cancel-loading"')

    const failed = await open({ settings: { isError: true } })
    expect(failed).toContain('data-blocked="true"')
    expect(failed).toContain('data-testid="cancel-failed"')

    const required = await open({
      settings: { data: { cancel_reason_required: true } },
      reasons: { data: { items: [{ id: 41, name: 'تغيّر الموعد' }], total: 1 } },
    })
    expect(required).toContain('data-blocked="true"')
    expect(required).toContain('data-testid="reason-required"')

    expect(await open({})).toContain('data-blocked="false"')
  })
})
