import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { answer, renderGated, type GatedCase } from '../../../utils/__tests__/renderGated'

const agent = {
  extension: { id: 8, number: '1001', userName: 'Sara' }, user: { id: 2, name: 'Sara' }, status: 'available', breakReason: null,
  queues: [], deviceRegistered: true, statusChangedAt: '2026-12-01T08:00:00Z', autoReason: null,
}
// The table draws the status cell of its one agent.
const table = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots['status-cell']?.({ row: { original: agent } })) })
const page: GatedCase = {
  file: 'pages/calls/agents.vue',
  stubs: { SharedDataTable: table },
  hooks: {
    useQuery: ((options: { queryKey: unknown }) => answer(JSON.stringify(Vue.toValue(options.queryKey)).includes('agents') ? { items: [agent], total: 1 } : { items: [], total: 0 })) as never,
    useTelephonySettingsQuery: () => answer({ agentStatusPolicy: 'supervisor' }),
    useDocumentVisibility: () => Vue.ref('visible'),
  },
}

describe('the call agents page', () => {
  it('lets a writer set an agent status and shows a reader the status only', async () => {
    const status = async (writable: boolean) => (await renderGated(page, writable)).control('telephony.agent.statusOf').map(found => found.attrs.disabled)
    expect(await status(true)).toEqual([false])
    expect(await status(false)).toEqual([true])
  })
})
