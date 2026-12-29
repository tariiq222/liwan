import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import * as calendarDate from '@liwan/ui/app/composables/calendarDate'
import * as formatDate from '@liwan/ui/app/utils/formatDate'
import * as kpiLink from '@liwan/ui/app/utils/kpiLink'
import * as recordNumberHeader from '@liwan/ui/app/utils/recordNumberHeader'
import * as safeReturnTo from '@liwan/ui/app/utils/safeReturnTo'
import * as appointmentKpis from '../appointmentKpis'
import * as appointmentList from '../appointmentList'
import * as appointmentTime from '../appointmentTime'
import * as routeQuery from '../routeQuery'
import { APPOINTMENT_PAGE_SIZE, APPOINTMENT_SEARCH_LIMIT, appointmentListQuery, paginateClientFilter } from '../appointmentList'

interface HostNode { parent: HostNode | null; children: HostNode[] }
const makeNode = (): HostNode => ({ parent: null, children: [] })
const { createApp: createHeadlessApp } = Vue.createRenderer<HostNode, HostNode>({
  patchProp: () => {},
  insert: (child, parent, anchor) => {
    if (child.parent) {
      const prev = child.parent.children.indexOf(child)
      if (prev !== -1) child.parent.children.splice(prev, 1)
    }
    child.parent = parent
    const index = anchor ? parent.children.indexOf(anchor) : -1
    if (index === -1) parent.children.push(child)
    else parent.children.splice(index, 0, child)
  },
  remove: (child) => {
    if (!child.parent) return
    const index = child.parent.children.indexOf(child)
    if (index !== -1) child.parent.children.splice(index, 1)
    child.parent = null
  },
  createElement: makeNode,
  createText: makeNode,
  createComment: makeNode,
  setText: () => {},
  setElementText: () => {},
  parentNode: node => node.parent,
  nextSibling: (node) => {
    const siblings = node.parent?.children
    if (!siblings) return null
    const index = siblings.indexOf(node)
    return index === -1 ? null : (siblings[index + 1] ?? null)
  },
})

describe('appointmentListQuery', () => {
  it('returns the list to its first page when the day or a filter changes', () => {
    expect(appointmentListQuery({ day: '2026-11-24', offset: '50', state: 'confirmed' }, { day: '2026-11-25' }))
      .toEqual({ day: '2026-11-25', state: 'confirmed' })
    expect(appointmentListQuery({ day: '2026-11-25', offset: '25' }, { state: 'pending' }))
      .toEqual({ day: '2026-11-25', state: 'pending' })
    expect(appointmentListQuery({ day: '2026-11-25', offset: '25', type_id: '3' }, { type_id: undefined }))
      .toEqual({ day: '2026-11-25' })
    expect(appointmentListQuery({ day: '2026-11-25', offset: '25' }, { q: 'سارة' }))
      .toEqual({ day: '2026-11-25', q: 'سارة' })
  })

  it('keeps the chosen page while the pager itself writes the offset', () => {
    expect(appointmentListQuery({ day: '2026-11-25', offset: '25' }, { offset: '50' }, false))
      .toEqual({ day: '2026-11-25', offset: '50' })
    expect(appointmentListQuery({ day: '2026-11-25', offset: '25' }, { offset: undefined }, false))
      .toEqual({ day: '2026-11-25' })
  })
})

describe('paginateClientFilter', () => {
  it('slices filtered items across pages and reports accurate total and page count', () => {
    const items = Array.from({ length: 30 }, (_, index) => index + 1)
    expect(paginateClientFilter(items, 0, APPOINTMENT_PAGE_SIZE)).toEqual({
      items: items.slice(0, 25),
      total: 30,
      page: 1,
      pages: 2,
    })
    expect(paginateClientFilter(items, 25, APPOINTMENT_PAGE_SIZE)).toEqual({
      items: items.slice(25, 30),
      total: 30,
      page: 2,
      pages: 2,
    })
    expect(paginateClientFilter([], 0, APPOINTMENT_PAGE_SIZE)).toEqual({
      items: [],
      total: 0,
      page: 1,
      pages: 1,
    })
  })
})

describe('Appointments list filtered pagination and lastPageOffset clamp', () => {
  const passthrough = Vue.defineComponent({
    inheritAttrs: false,
    setup: (_, { slots }) => () => Vue.h('div', [
      slots.filters?.(),
      slots.default?.(),
      slots.search?.(),
      slots.scope?.(),
      slots.footer?.(),
    ]),
  })

  it('fetches limit=200 at offset=0 when searching bookings, paginates filtered matches, and exposes truncated state', async () => {
    const route = Vue.reactive({ query: { day: '2026-11-25', q: 'سارة', offset: '25' } as Record<string, string>, fullPath: '/appointments?day=2026-11-25&q=سارة&offset=25' })
    const replace = vi.fn()
    let capturedParams: Record<string, unknown> = {}
    let renderedRows: unknown[] = []
    let footerProps: Record<string, unknown> = {}
    let truncatedAlert = false

    const allRows = Array.from({ length: 30 }, (_, index) => ({
      id: index + 1,
      reference: `APT-${index + 1}`,
      requester_name: index < 27 ? `سارة ${index + 1}` : `أحمد ${index + 1}`,
      type_name: 'استشارة',
      timezone: 'Asia/Riyadh',
      start: '2026-11-25T10:00:00Z',
      state: 'confirmed',
    }))
    const data = Vue.ref({ items: allRows, total: 240 })

    const List = loadShared(resolve(import.meta.dirname, '../../components/appointments/AppointmentsBookingList.vue'), {
      globals: {
        useRoute: () => route,
        useRouter: () => ({ replace }),
        useAccess: () => ({ can: () => true }),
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
          useAppointmentBookings: (params: () => Record<string, unknown>) => {
            Vue.watchEffect(() => { capturedParams = params() })
            return { data, isLoading: Vue.ref(false), isFetching: Vue.ref(false), error: Vue.ref(null), refetch: () => {} }
          },
        },
      },
    })

    const app = createHeadlessApp({ setup: () => () => Vue.h(List) })
    app.component('SharedListCard', passthrough)
    app.component('SharedFilterBar', passthrough)
    app.component('SharedDateField', passthrough)
    app.component('SharedTimelineControls', passthrough)
    app.component('UInput', passthrough)
    app.component('USelect', passthrough)
    app.component('UButton', passthrough)
    app.component('NuxtLink', passthrough)
    app.component('SharedRecordNumber', passthrough)
    app.component('SharedStatusBadge', passthrough)
    app.component('UAlert', Vue.defineComponent({
      inheritAttrs: false,
      setup(_, { attrs }) {
        return () => {
          if (attrs['data-testid'] === 'appointments-search-truncated') truncatedAlert = true
          return null
        }
      },
    }))
    app.component('SharedDataTable', Vue.defineComponent({
      inheritAttrs: false,
      props: { rows: { type: Array, default: () => [] } },
      setup(props) {
        return () => {
          renderedRows = props.rows
          return null
        }
      },
    }))
    app.component('SharedListFooter', Vue.defineComponent({
      inheritAttrs: false,
      props: { countLabel: String, page: Number, pages: Number },
      setup(props) {
        return () => {
          footerProps = { countLabel: props.countLabel, page: props.page, pages: props.pages }
          return null
        }
      },
    }))

    app.mount(makeNode())
    await Vue.nextTick()

    expect(capturedParams).toMatchObject({ limit: APPOINTMENT_SEARCH_LIMIT, offset: 0 })
    // 27 matching rows out of 30; page 2 (offset=25) shows rows 26 and 27.
    expect(renderedRows).toHaveLength(2)
    expect(footerProps).toMatchObject({ page: 2, pages: 2 })
    expect(truncatedAlert).toBe(true)
    expect(replace).not.toHaveBeenCalled()

    // Shrinking filtered matches below offset=25 clamps offset back to page 1.
    data.value = { items: allRows.slice(0, 10), total: 10 }
    await Vue.nextTick()
    expect(replace).toHaveBeenCalledWith({ query: { day: '2026-11-25', q: 'سارة' } })

    app.unmount()
  })

  it('clamps past-the-end offset on AppointmentTypesList and AppointmentResourcesList after archiving the last row of page 2', async () => {
    for (const target of [
      {
        file: '../../components/appointments/AppointmentTypesList.vue',
        composableModule: '@/composables/appointments/useAppointmentTypes',
        composableKey: 'useAppointmentTypes',
        mutationKey: 'useAppointmentTypeMutation',
      },
      {
        file: '../../components/appointments/AppointmentResourcesList.vue',
        composableModule: '@/composables/appointments/useAppointmentResources',
        composableKey: 'useAppointmentResources',
        mutationKey: 'useAppointmentResourceMutation',
      },
    ]) {
      const route = Vue.reactive({ query: { offset: '25' } as Record<string, string>, fullPath: '/appointments/list?offset=25' })
      const replace = vi.fn()
      const data = Vue.ref({ items: [] as unknown[], total: 25 })

      const List = loadShared(resolve(import.meta.dirname, target.file), {
        globals: {
          useRoute: () => route,
          useRouter: () => ({ replace }),
          useAccess: () => ({ can: () => true }),
        },
        modules: {
          '@liwan/ui/app/utils/recordNumberHeader': recordNumberHeader,
          '@liwan/ui/app/utils/safeReturnTo': safeReturnTo,
          '@/utils/appointmentList': appointmentList,
        '@/utils/appointmentTime': appointmentTime,
          '@/utils/routeQuery': routeQuery,
          [target.composableModule]: {
            [target.composableKey]: () => ({ data, isLoading: Vue.ref(false), isFetching: Vue.ref(false), error: Vue.ref(null), refetch: () => {} }),
            [target.mutationKey]: () => ({ mutateAsync: async () => ({}), isPending: Vue.ref(false) }),
          },
        },
      })

      const app = createHeadlessApp({ setup: () => () => Vue.h(List) })
      for (const name of ['SharedListCard', 'SharedFilterBar', 'SharedSegmentedControl', 'SharedRecordSection', 'SharedDataTable', 'SharedListFooter', 'SharedInlineConfirm', 'SharedUnsavedChanges', 'SharedFormField', 'SharedFormActions', 'SharedRecordNumber', 'SharedStatusBadge', 'SharedRowActions', 'NuxtLink', 'UInput', 'USelect', 'UButton', 'UAlert']) {
        app.component(name, passthrough)
      }

      app.mount(makeNode())
      await Vue.nextTick()
      // Trigger reactive update simulating the archive invalidation returning 0 rows on page 2 with total=25.
      data.value = { items: [], total: 25 }
      await Vue.nextTick()

      expect(replace, target.file).toHaveBeenCalledWith({ query: {} })
      app.unmount()
    }
  })
})
