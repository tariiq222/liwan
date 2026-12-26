import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { mountScript } from '../../components/inbox/__tests__/scriptHarness'

it('reads flow responses from visible submission snapshots without requesting form administration', () => {
  const requested: unknown[] = []
  const { state } = mountScript(new URL('../inbox/flows/[flowId].vue', import.meta.url), {
    InboxFlowResponsesTable: {}, useRoute: () => ({ params: { flowId: '9' }, query: {} }),
    useRouter: () => ({ replace: vi.fn() }), useAccess: () => ({ canView: () => false }),
    useInboxFlow: (id: Vue.MaybeRefOrGetter<number | null>) => { requested.push(Vue.toValue(id)); return { data: Vue.ref(null), isPending: Vue.ref(true), error: Vue.ref(null) } },
    useInboxFlowSubmissions: () => ({ data: Vue.ref({ items: [{ id: 1, flow: { id: 9, name: 'Saved answer form' }, answers: [{ key: 'name', label: 'Name', kind: 'text_input', value: 'Sara' }] }], total: 1 }), isPending: Vue.ref(false) }),
  }, {})
  expect(requested).toEqual([null])
  expect(state.loading).toBe(false)
  expect(state.flowName).toBe('Saved answer form')
  expect(state.rows).toHaveLength(1)
})

describe('channel automation settings', () => {
  it('loads the automation reference for an automation manager without channel administration', () => {
    const admin = vi.fn(() => { throw new Error('admin lookup must not run') })
    const { state } = mountScript(new URL('../settings/apps/inbox/channels/[id]/automation.vue', import.meta.url), {
      InboxChannelAutomationForm: {}, InboxChannelTabs: {},
      useRoute: () => ({ params: { id: '4' } }),
      useInboxChannel: admin,
      useInboxAutomationChannels: () => ({ data: Vue.ref({ items: [{ id: 4, name: 'TikTok', kind: 'tiktok', state: 'connected' }] }), isPending: Vue.ref(false), error: Vue.ref(null) }),
      useInboxChannelAutomation: () => ({ data: Vue.ref({}), isPending: Vue.ref(false) }),
    }, {})
    expect(state.channel.kind).toBe('tiktok')
    expect(state.pageError).toBeNull()
    expect(admin).not.toHaveBeenCalled()
  })
})
