import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'

const nothing = Vue.defineComponent({ inheritAttrs: false, setup: () => () => null })
const RecordPage = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('div', [slots.actions?.()]) })

async function actions({ isDefault = false, manage = true } = {}) {
  const schedule = { id: 4, name: 'Day', tz: 'UTC', two_weeks: false, hours_per_week: 20, active: true, is_default: isDefault, color: 'teal', attendances: [] }
  const html = await renderShared(resolve(import.meta.dirname, '../schedules/[scheduleId].vue'), {}, {}, {
    modules: {
      '@/utils/recordListOrigin': { owningListBack: () => '/hr/shifts/schedules' },
      '@/utils/hrShiftWeek': { sortShiftLines: () => [] },
      '@/composables/useApi': { ApiError: class {} },
      '@/composables/useHrShifts': {
        useArchiveHrShiftSchedule: () => ({ mutateAsync: async () => undefined, isPending: Vue.ref(false) }),
        useHrShiftSchedule: () => ({ data: Vue.ref(schedule), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: () => undefined }),
      },
      '@/components/hr/shifts/ShiftScheduleForm.vue': { __esModule: true, default: nothing },
    },
    globals: {
      useRoute: () => ({ params: { scheduleId: '4' }, query: {}, hash: '' }),
      useRecordListPaths: () => Vue.ref(['/hr/shifts/schedules']),
      useAccess: () => ({ can: () => manage }),
    },
    stubs: { SharedRecordPage: RecordPage },
  })
  return { edit: html.includes('hr-shift-schedule-edit'), archive: html.includes('hr-shift-schedule-archive'), html }
}

describe('/hr/shifts/schedules/{id} actions', () => {
  it('offers only the colour edit on the company default schedule', async () => {
    const page = await actions({ isDefault: true })
    expect(page).toMatchObject({ edit: true, archive: false })
    expect(page.html).toContain('hrShifts.editColor')
  })

  it('offers the full edit and the archive on any other schedule', async () => {
    const page = await actions()
    expect(page).toMatchObject({ edit: true, archive: true })
    expect(page.html).toContain('hrShifts.editSchedule')
  })

  it('offers neither without hr.shifts.manage', async () => {
    expect(await actions({ isDefault: true, manage: false })).toMatchObject({ edit: false, archive: false })
  })
})
