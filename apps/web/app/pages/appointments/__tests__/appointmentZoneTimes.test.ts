import { resolve } from 'node:path'
import * as Vue from 'vue'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as calendarDate from '@liwan/ui/app/composables/calendarDate'
import * as formatDate from '@liwan/ui/app/utils/formatDate'
import * as kpiLink from '@liwan/ui/app/utils/kpiLink'
import * as recordNumberHeader from '@liwan/ui/app/utils/recordNumberHeader'
import * as safeReturnTo from '@liwan/ui/app/utils/safeReturnTo'
import * as appointmentKpis from '../../../utils/appointmentKpis'
import * as appointmentList from '../../../utils/appointmentList'
import * as routeQuery from '../../../utils/routeQuery'
import * as appointmentTime from '../../../utils/appointmentTime'

// 03:00 UTC on 28 December is 06:00 on the 28th in the type's zone and 22:00 on the 27th in the viewer's.
const booking = { id: 1, reference: 'APT-1', state: 'confirmed', type_name: 'استشارة', requester_name: 'سارة', day: '2026-12-28', timezone: 'Asia/Riyadh', start: '2026-12-28T03:00:00Z' }
const data = Vue.ref({ items: [booking], total: 1 })

const block = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', [slots.default?.()]) })
const table = Vue.defineComponent({
  props: ['rows'],
  setup: (props, { slots }) => () => Vue.h('div', (props.rows as Record<string, unknown>[]).map(row => [slots['start-cell']?.({ row: { original: row } }), slots['mobile-row']?.({ row })])),
})

const render = (file: string) => renderShared(resolve(import.meta.dirname, file), {}, {}, {
  globals: {
    useRoute: () => ({ query: { day: '2026-12-28', scale: 'day' }, fullPath: '/appointments' }),
    useRouter: () => ({ replace: () => undefined }),
    useAccess: () => ({ can: () => true }),
  },
  stubs: {
    SharedDataTable: table,
    ...Object.fromEntries(['SharedListCard', 'SharedTimelineFrame', 'SharedPageState', 'SharedFilterBar', 'SharedDateField', 'SharedTimelineControls', 'SharedListFooter', 'SharedRecordNumber', 'SharedStatusBadge', 'SharedEmptyState', 'USelect', 'UInput'].map(name => [name, block])),
  },
  modules: {
    '@liwan/ui/app/composables/calendarDate': calendarDate,
    '@liwan/ui/app/utils/formatDate': formatDate,
    '@liwan/ui/app/utils/kpiLink': kpiLink,
    '@liwan/ui/app/utils/recordNumberHeader': recordNumberHeader,
    '@liwan/ui/app/utils/safeReturnTo': safeReturnTo,
    '@/utils/appointmentKpis': appointmentKpis,
    '@/utils/appointmentList': appointmentList,
    '@/utils/appointmentTime': appointmentTime,
    '@/utils/routeQuery': routeQuery,
    '@/composables/appointments/useAppointmentTypes': { useAppointmentTypes: () => ({ data: Vue.ref({ items: [], total: 0 }) }) },
    '@/composables/appointments/useAppointments': {
      useAppointmentBookings: () => ({ data, isLoading: Vue.ref(false), isFetching: Vue.ref(false), error: Vue.ref(null), refetch: () => undefined }),
    },
  },
})

describe('booking times in the views', () => {
  const originalTimezone = process.env.TZ
  beforeAll(() => { process.env.TZ = 'America/New_York' })
  afterAll(() => {
    if (originalTimezone === undefined) delete process.env.TZ
    else process.env.TZ = originalTimezone
  })

  it('lists the date and time of the zone the day belongs to', async () => {
    const html = await render('../../../components/appointments/AppointmentsBookingList.vue')
    expect(html).toContain('28/12/2026 06:00')
    expect(html).not.toContain('27/12/2026')
  })

  it('shows the same time on the calendar', async () => {
    const html = await render('../calendar.vue')
    expect(html).toContain('06:00')
    expect(html).not.toContain('22:00')
  })
})
