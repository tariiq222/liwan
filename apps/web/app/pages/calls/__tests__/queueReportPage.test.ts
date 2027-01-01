import { resolve } from 'node:path'
import * as Vue from 'vue'
import * as contracts from '@liwan/contracts'
import { describe, expect, it } from 'vitest'
import { loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as dates from '@liwan/ui/app/utils/formatDate'
import * as registry from '../../../modules/registry'
import * as accessPolicy from '../../../utils/accessPolicy'
import * as helpers from '../../../components/telephony/queueReport'

const pass = Vue.defineComponent({ setup(_, { slots }) { return () => Vue.h('div', [slots.actions?.(), slots.filters?.(), slots.default?.()]) } })
const empty = Vue.defineComponent({ render: () => null })
async function reportPage(query: Record<string, unknown>, action?: 'queue' | 'clear', cachedReport: unknown = null, platform?: { readable_features: string[]; writable_features: string[] }) {
  const queueEnabled: boolean[] = []
  const requests: Record<string, unknown>[] = []
  const navigations: { query: Record<string, unknown> }[] = []
  const html = await renderShared(resolve(import.meta.dirname, '../reports.vue'), {}, {}, {
    globals: {
      useI18n: () => ({ t: (key: string, params?: { company?: string }) => params?.company ? `${key} ${params.company}` : key, n: (value: number) => String(value) }), useMe: () => ({ me: Vue.ref({ tz: 'UTC', company: { id: 1 }, companies: [{ id: 1, name: 'Company 1' }, { id: 2, name: 'Company 2' }], capabilities: ['telephony.use', 'telephony.supervise'], platform }) }),
      useRoute: () => ({ query }), useRouter: () => ({ replace: (value: { query: Record<string, unknown> }) => navigations.push(value) }),
      useApi: () => ({ $api: (_path: string, options: { query: Record<string, unknown> }) => { requests.push(options.query); return Promise.resolve({}) } }),
    },
    modules: {
      '@liwan/contracts': contracts, '@/modules/registry': registry, '@/utils/accessPolicy': accessPolicy, '@liwan/ui/app/utils/formatDate': dates, '@/components/telephony/queueReport': helpers,
      '@/components/telephony/TelephonyQueueReportTable.vue': { __esModule: true, default: Vue.defineComponent({ render: () => Vue.h('p', 'report-data-visible') }) }, '@/components/telephony/TelephonyReportSchedulesCard.vue': { __esModule: true, default: Vue.defineComponent({ render: () => Vue.h('p', 'schedules-visible') }) },
      '@/composables/telephony/queuePresentation': { TELEPHONY_QUEUES_FEATURE: 'telephony.queues', useTelephonyQueuesQuery: (enabled: { value: boolean }) => { queueEnabled.push(enabled.value); return { data: Vue.ref({ items: [] }) } } },
      '@/composables/telephony/useReportSchedules': { useReportScheduleAccess: () => Vue.ref(true) }, '@/utils/saveBlob': { saveBlob: () => {} },
      '@tanstack/vue-query': { useQuery: (options: { enabled: { value: boolean }; queryFn: (context: object) => unknown }) => { if (options.enabled.value) options.queryFn({}); return { data: Vue.ref(cachedReport), isFetching: Vue.ref(false), isError: Vue.ref(false), isLoading: Vue.ref(false), error: Vue.ref(null) } } },
    },
    stubs: {
      SharedListPage: pass, SharedListCard: loadShared('ListCard'), SharedFilterField: pass, SharedDateField: empty, SharedPersonPicker: empty, SharedPageState: pass, SharedForbiddenState: Vue.defineComponent({ props: ['description'], setup: props => () => Vue.h('p', props.description) }), SharedKpiStrip: empty, SharedEmptyState: Vue.defineComponent({ props: ['title', 'description'], setup: props => () => Vue.h('div', [Vue.h('p', props.title), Vue.h('p', props.description)]) }),
      SharedFilterBar: Vue.defineComponent({ emits: ['clear'], setup(_, { slots, emit }) { if (action === 'clear') emit('clear'); return () => Vue.h('div', slots.default?.()) } }),
      USelect: Vue.defineComponent({ emits: ['update:modelValue'], setup(_, { emit }) { if (action === 'queue') emit('update:modelValue', '9'); return () => Vue.h('div') } }),
    },
  })
  return { html, requests, navigations, queueEnabled }
}

describe('scheduled report calendar context', () => {
  it('reads the report while telephony is readable and not writable', async () => {
    const screen = await reportPage({}, undefined, null, { readable_features: ['telephony.enabled', 'telephony.queues'], writable_features: [] })
    expect(screen.requests).toHaveLength(1)
    expect(screen.html).not.toContain('telephony.reports.forbidden')
  })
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


describe('protected report company guidance', () => {
  it('reads an explicit own-company link and preserves the exact id in API requests', async () => {
    const screen = await reportPage({ companyId: '1', from: '2026-12-01', to: '2026-12-11' })
    expect(screen.requests[0]?.companyId).toBe('1')
    expect(screen.queueEnabled).toEqual([true])
    expect(screen.html).toContain('schedules-visible')
    expect(screen.html).not.toContain('telephony.reports.companyContextTitle')
  })
  it.each(['queue', 'clear'] as const)('retains intended company exactly when changing %s filters', async (action) => {
    const screen = await reportPage({ companyId: '1', timeZone: 'Asia/Riyadh', queueId: '8' }, action)
    expect(screen.navigations[0]?.query.companyId).toBe('1')
    expect(screen.navigations[0]?.query.timeZone).toBe('Asia/Riyadh')
  })
  it.each([{ companyId: '2' }, { companyId: '0' }, { companyId: 'x' }, { companyId: null }, { companyId: ['1'] }, { companyId: ['1', '1'] }])('blocks report reads and cached report controls for company reference $companyId', async ({ companyId }) => {
    const cached = { from: '2026-12-01', to: '2026-12-11', timeZone: 'UTC', summary: { total: 2, answered: 1, abandoned: 1, other: 0, averageWaitSeconds: 5, averageTalkSeconds: 40, handleSeconds: 50, averageHandleSeconds: 50, recordingsAvailable: null, waitCount: 2, talkCount: 1 }, byQueue: [], byAgent: [], byDate: [] }
    const screen = await reportPage({ companyId }, undefined, cached)
    expect(screen.requests).toEqual([])
    expect(screen.queueEnabled).toEqual([false])
    expect(screen.html).toContain('telephony.reports.companyContextTitle')
    expect(screen.html).toContain(companyId === '2' ? 'telephony.reports.companyMismatch' : 'telephony.reports.companyInvalid')
    if (companyId === '2') expect(screen.html).toContain('Company 2')
    expect(screen.html).not.toContain('schedules-visible')
    expect(screen.html).not.toContain('report-data-visible')
    expect(screen.html).not.toContain('telephony.reports.export')
    expect(screen.navigations).toEqual([])
  })
})
