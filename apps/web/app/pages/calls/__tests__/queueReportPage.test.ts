import { resolve } from 'node:path'
import * as Vue from 'vue'
import * as contracts from '@liwan/contracts'
import { describe, expect, it } from 'vitest'
import { loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as dates from '@liwan/ui/app/utils/formatDate'
import * as registry from '../../../modules/registry'
import * as helpers from '../../../components/telephony/queueReport'

const pass = Vue.defineComponent({ setup(_, { slots }) { return () => Vue.h('div', [slots.filters?.(), slots.default?.()]) } })
const empty = Vue.defineComponent({ render: () => null })
async function reportPage(query: Record<string, unknown>, action?: 'queue' | 'clear') {
  const requests: Record<string, unknown>[] = []
  const navigations: { query: Record<string, unknown> }[] = []
  const html = await renderShared(resolve(import.meta.dirname, '../reports.vue'), {}, {}, {
    globals: {
      useI18n: () => ({ t: (key: string) => key }), useMe: () => ({ me: Vue.ref({ tz: 'UTC' }) }),
      useRoute: () => ({ query }), useRouter: () => ({ replace: (value: { query: Record<string, unknown> }) => navigations.push(value) }),
      useApi: () => ({ $api: (_path: string, options: { query: Record<string, unknown> }) => { requests.push(options.query); return Promise.resolve({}) } }),
    },
    modules: {
      '@liwan/contracts': contracts, '@/modules/registry': registry, '@liwan/ui/app/utils/formatDate': dates, '@/components/telephony/queueReport': helpers,
      '@/components/telephony/TelephonyQueueReportTable.vue': { __esModule: true, default: empty }, '@/components/telephony/TelephonyReportSchedulesCard.vue': { __esModule: true, default: empty },
      '@/composables/telephony/queuePresentation': { TELEPHONY_QUEUES_FEATURE: 'telephony.queues', useTelephonyQueuesQuery: () => ({ data: Vue.ref({ items: [] }) }) },
      '@/composables/telephony/useReportSchedules': { useReportScheduleAccess: () => Vue.ref(true) }, '@/utils/saveBlob': { saveBlob: () => {} },
      '@tanstack/vue-query': { useQuery: (options: { queryFn: (context: object) => unknown }) => { options.queryFn({}); return { data: Vue.ref(null), isLoading: Vue.ref(false), error: Vue.ref(null) } } },
    },
    stubs: {
      SharedListPage: pass, SharedListCard: loadShared('ListCard'), SharedFilterField: pass, SharedDateField: empty, SharedPersonPicker: empty, SharedPageState: pass, SharedForbiddenState: empty, SharedKpiStrip: empty, SharedEmptyState: empty,
      SharedFilterBar: Vue.defineComponent({ emits: ['clear'], setup(_, { slots, emit }) { if (action === 'clear') emit('clear'); return () => Vue.h('div', slots.default?.()) } }),
      USelect: Vue.defineComponent({ emits: ['update:modelValue'], setup(_, { emit }) { if (action === 'queue') emit('update:modelValue', '9'); return () => Vue.h('div') } }),
    },
  })
  return { html, requests, navigations }
}

describe('scheduled report calendar context', () => {
  it('sends and displays the explicit timezone from a direct report URL', async () => {
    const screen = await reportPage({ from: '2026-12-01', to: '2026-12-11', timeZone: 'Asia/Riyadh', queueId: '8' })
    expect(screen.requests).toContainEqual({ from: '2026-12-01', to: '2026-12-11', timeZone: 'Asia/Riyadh', queueId: 8, user_id: undefined })
    expect(screen.html).toContain('telephony.reports.timezone')
    expect(screen.html).toContain('Asia/Riyadh')
  })
  it.each(['queue', 'clear'] as const)('keeps the calendar timezone when the user changes %s filters', async (action) => {
    const screen = await reportPage({ from: '2026-12-01', to: '2026-12-11', timeZone: 'America/New_York', queueId: '8' }, action)
    expect(screen.navigations).toHaveLength(1)
    expect(screen.navigations[0]?.query.timeZone).toBe('America/New_York')
    expect(screen.navigations[0]?.query.queueId).toBe(action === 'queue' ? '9' : undefined)
  })
  it('keeps regular reports without an explicit timezone unchanged', async () => {
    const screen = await reportPage({ from: '2026-12-01', to: '2026-12-11' })
    expect(screen.requests[0]).not.toHaveProperty('timeZone')
    expect(screen.html).not.toContain('telephony.reports.timezone')
  })
})
