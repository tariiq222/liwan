import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as tones from '../../../../utils/hrShiftRequestTone'

const Link = Vue.defineComponent({
  inheritAttrs: false,
  props: { to: { type: Object, required: true } },
  setup: (props, { slots }) => () => Vue.h('a', { href: (props.to as { path: string }).path }, slots.default?.()),
})
const DataTable = Vue.defineComponent({
  inheritAttrs: false,
  props: { rows: { type: Array, required: true }, columns: { type: Array, required: true } },
  setup: (props, { slots }) => () => Vue.h('table', [
    Vue.h('tr', (props.columns as { header: string }[]).map(column => Vue.h('th', column.header))),
    ...(props.rows as Record<string, unknown>[]).map(row =>
      Vue.h('tr', (props.columns as { accessorKey: string }[]).map(column => Vue.h('td', slots[`${column.accessorKey}-cell`]?.({ row: { original: row } }))))),
  ]),
})
const Badge = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('span', String(attrs.label)) })
const Empty = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('p', String(attrs.title)) })

const row = (id: number, state: string) => ({
  id, state, employee: { id, name: `employee ${id}` }, requested_by: { id: 9, name: 'requester' },
  date_start: '2026-11-02', date_end: null, note: 'evenings',
  decided_by: state === 'pending' ? null : { id: 3, name: 'the manager' },
  decided_at: state === 'pending' ? null : '2026-11-03T08:30:00Z',
})

const render = (requests: unknown[]) => renderShared(resolve(import.meta.dirname, '../ShiftRequestTable.vue'), { requests, caption: 'requests' }, {}, {
  modules: {
    '@liwan/ui/app/utils/safeReturnTo': { returnToQuery: (value: string) => ({ returnTo: value }) },
    '@/utils/hrShiftRequestTone': tones,
    '@liwan/ui/app/utils/formatDate': { formatDateTime: (value: string | null) => value ? `at ${value}` : '' },
  },
  globals: {
    useRoute: () => ({ path: '/hr/shifts/requests', fullPath: '/hr/shifts/requests' }),
    useHrShiftPeriod: () => () => 'period',
  },
  stubs: { NuxtLink: Link, SharedDataTable: DataTable, SharedStatusBadge: Badge, SharedEmptyState: Empty },
})

describe('ShiftRequestTable', () => {
  it('each row shows its state label and links to /hr/shifts/requests/<id>', async () => {
    const html = await render([row(4, 'pending'), row(5, 'applied'), row(6, 'rejected'), row(7, 'withdrawn')])
    for (const [id, state] of [[4, 'pending'], [5, 'applied'], [6, 'rejected'], [7, 'withdrawn']] as const) {
      expect(html).toContain(`href="/hr/shifts/requests/${id}"`)
      expect(html).toContain(`hrShifts.requests.state.${state}`)
    }
  })

  it('shows who decided a request and when', async () => {
    const decided = await render([row(5, 'applied')])
    for (const text of ['hrShifts.requests.decidedBy', 'hrShifts.requests.decidedAt', 'the manager', 'at 2026-11-03T08:30:00Z']) {
      expect(decided).toContain(text)
    }
    const waiting = await render([row(4, 'pending')])
    expect(waiting).not.toContain('at ')
  })

  it('shows the empty text without rows', async () => {
    const html = await render([])
    expect(html).toContain('hrShifts.requests.empty')
    expect(html).not.toContain('<table')
  })
})
