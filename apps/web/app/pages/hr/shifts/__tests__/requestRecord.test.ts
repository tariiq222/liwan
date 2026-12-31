import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../../composables/useApi'
import * as tones from '../../../../utils/hrShiftRequestTone'

const Link = Vue.defineComponent({
  inheritAttrs: false,
  props: { to: { type: String, required: true } },
  setup: (props, { slots }) => () => Vue.h('a', { href: props.to }, slots.default?.()),
})
const Slots = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('div', [slots.default?.(), slots.aside?.()]) })
const Row = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => Vue.h('div', [String(attrs.label), slots.default?.() ?? String(attrs.value)]),
})
const nothing = Vue.defineComponent({ inheritAttrs: false, setup: () => () => null })

const decided = {
  id: 12, state: 'applied', employee: { id: 4, name: 'employee' }, requested_by: { id: 9, name: 'requester' },
  date_start: '2026-11-02', date_end: null, note: 'evenings', rejection_reason: null,
  decided_by: { id: 3, name: 'the manager' }, decided_at: '2026-11-03T08:30:00Z', assignment_id: 77,
}

const render = (request: object) => renderShared(resolve(import.meta.dirname, '../requests/[requestId].vue'), {}, {}, {
  modules: {
    '@/utils/recordListOrigin': { owningListBack: () => '/hr/shifts/requests' },
    '@/utils/hrShiftRequestTone': tones,
    '@/composables/useApi': { ApiError },
    '@/composables/useHrShiftRequests': {
      useHrShiftRequest: () => ({ data: Vue.ref(request), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: () => undefined }),
    },
    '@/components/hr/shifts/ShiftRequestDecision.vue': { __esModule: true, default: nothing },
    '@liwan/ui/app/utils/formatDate': { formatDateTime: (value: string) => `at ${value}` },
  },
  globals: {
    useRoute: () => ({ params: { requestId: '12' }, query: {}, hash: '' }),
    useRecordListPaths: () => Vue.ref(['/hr/shifts/requests']),
    useHrShiftPeriod: () => () => 'period',
  },
  stubs: {
    NuxtLink: Link, SharedRecordPage: Slots, SharedIdentityCard: nothing, SharedRecordSection: Slots,
    SharedPropertiesPanel: Slots, SharedPropertyRow: Row, SharedStatusBadge: nothing,
  },
})

describe('/hr/shifts/requests/[requestId] decision facts', () => {
  it('shows who decided, when, and links the resulting assignment', async () => {
    const html = await render(decided)
    for (const text of ['hrShifts.requests.decidedBy', 'the manager', 'hrShifts.requests.decidedAt', 'at 2026-11-03T08:30:00Z', 'hrShifts.requests.appliedSchedule']) {
      expect(html).toContain(text)
    }
    expect(html).toContain('href="/hr/shifts/assignments/77"')
  })

  it('shows none of them while the request waits', async () => {
    const html = await render({ ...decided, state: 'pending', decided_by: null, decided_at: null, assignment_id: null })
    expect(html).not.toContain('hrShifts.requests.decided')
    expect(html).not.toContain('hrShifts.requests.appliedSchedule')
    expect(html).not.toContain('/hr/shifts/assignments/')
  })
})
