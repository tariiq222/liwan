import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'

const nothing = Vue.defineComponent({ inheritAttrs: false, setup: () => () => null })
const ListPage = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('div', [slots.actions?.()]) })
const query = (total?: number) => ({
  data: Vue.ref(total === undefined ? undefined : { items: [], total }), error: Vue.ref(null),
  isLoading: Vue.ref(total === undefined), isFetching: Vue.ref(false), refetch: () => undefined,
})

async function render({ manage = false, readOnly = false, total = 0 as number | undefined } = {}) {
  let asked: unknown
  const html = await renderShared(resolve(import.meta.dirname, '../../shifts.vue'), {}, {}, {
    modules: {
      '@liwan/ui/app/components/shared/data/FilterBar.vue': { __esModule: true, default: nothing },
      '@/composables/useApi': { ApiError: class {} },
      '@/composables/useHrShifts': {
        HR_SHIFTS_PAGE_SIZE: 25,
        useDeleteHrShiftAssignment: () => ({ mutateAsync: async () => undefined, isPending: Vue.ref(false) }),
        useHrShiftAssignments: () => query(0),
        useHrShiftSchedules: () => query(0),
        useHrShiftSettings: () => query(0),
      },
      '@/composables/useHrShiftRequests': {
        useHrShiftRequests: (params: Vue.Ref<unknown>, enabled: Vue.Ref<boolean>) => {
          asked = { params: Vue.toValue(params), enabled: Vue.toValue(enabled) }
          return query(total)
        },
      },
      '@/components/hr/EmployeeSearchSelect.vue': { __esModule: true, default: nothing },
      '@/components/hr/shifts/ShiftAssignmentTable.vue': { __esModule: true, default: nothing },
      '@liwan/ui/app/utils/safeReturnTo': { returnToQuery: () => ({}) },
      '@liwan/ui/app/utils/formatDate': { formatDate: () => '' },
      '@/utils/hrKpis': { hrShiftKpiQueries: () => ({ planned: {}, today: {} }), hrShiftKpiTiles: () => [] },
    },
    globals: {
      useRoute: () => ({ path: '/hr/shifts', fullPath: '/hr/shifts', query: {}, hash: '' }),
      useRouter: () => ({ replace: () => undefined }),
      // A read-only tenant refuses the write capability to `can`, while the page stays readable.
      useAccess: () => {
        const canView = (capability: string) => capability === 'hr.shifts.read' || (manage && capability === 'hr.shifts.manage')
        return { canView, can: (capability: string) => canView(capability) && !(readOnly && capability === 'hr.shifts.manage') }
      },
      useHrEmployee: () => ({ data: Vue.ref(undefined) }),
      useKpiVisibility: () => ({ shown: Vue.ref(false) }),
    },
    stubs: {
      SharedListPage: ListPage, SharedKpiStrip: nothing, SharedListCard: nothing, SharedInlineConfirm: nothing, NuxtPage: nothing,
    },
  })
  return { shown: html.includes('hr-shifts-requests-link'), asked }
}

describe('/hr/shifts requests button', () => {
  it('is shown to a shift manager without waiting for the list', async () => {
    const page = await render({ manage: true, total: undefined })
    expect(page.shown).toBe(true)
    expect(page.asked).toMatchObject({ enabled: false })
  })

  it('is shown to a shift manager on a read-only tenant', async () => {
    const page = await render({ manage: true, readOnly: true })
    expect(page.shown).toBe(true)
    expect(page.asked).toMatchObject({ enabled: false })
  })

  it('is shown to a reader who has a request, found with a limit-1 query of their own', async () => {
    const page = await render({ total: 2 })
    expect(page.shown).toBe(true)
    expect(page.asked).toEqual({ params: { mine: true, limit: 1, offset: 0 }, enabled: true })
  })

  it('is hidden from a reader with no request, and while loading', async () => {
    expect((await render({ total: 0 })).shown).toBe(false)
    expect((await render({ total: undefined })).shown).toBe(false)
  })
})
