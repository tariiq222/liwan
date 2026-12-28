import { readFileSync } from 'node:fs'
import { compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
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

it('filters orders by WhatsApp channels only, ignoring another kind named in the address', () => {
  const asked: { channel_id?: number }[] = []
  const mount = (channelId: string) => mountScript(new URL('../inbox/orders/index.vue', import.meta.url), {
    useRoute: () => ({ path: '/inbox/orders', fullPath: '/inbox/orders', query: { channel_id: channelId } }), useRouter: () => ({ replace: vi.fn() }),
    useInboxCatalogEnabled: () => Vue.ref(true), useKpiVisibility: () => ({ shown: Vue.ref(false) }), useInboxOrderKpis: () => ({}),
    useInboxChannelWork: () => ({ data: Vue.ref({ items: [{ id: 1, name: 'WhatsApp', kind: 'whatsapp' }, { id: 2, name: 'TikTok', kind: 'tiktok' }], total: 2 }) }),
    useInboxOrders: (query: () => { channel_id?: number }) => { asked.push(query()); return { data: Vue.ref({ items: [], total: 0 }) } },
    listPageNumber: () => 1, useLastPageClamp: () => {},
  }, {}).state
  expect(mount('1').channelItems.map((item: { value: string }) => item.value)).toEqual(['all', '1'])
  mount('2')
  expect(asked.map(query => query.channel_id)).toEqual([1, undefined])
})

describe('channel automation settings', () => {
  it.each(['whatsapp', 'tiktok'])('hands the %s kind of the channel to the automatic-messages form', async (kind) => {
    const page = new URL('../settings/apps/inbox/auto-messages/[id].vue', import.meta.url)
    const { state } = mountScript(page, {
      InboxChannelAutomationForm: {}, useRoute: () => ({ params: { id: '4' } }),
      useInboxAutomationChannels: () => ({ data: Vue.ref({ items: [{ id: 4, name: 'Channel', kind }] }), isPending: Vue.ref(false), error: Vue.ref(null) }),
      useInboxChannelAutomation: () => ({ data: Vue.ref({}), isPending: Vue.ref(false), error: Vue.ref(null) }),
    }, {})
    const filename = decodeURIComponent(page.pathname)
    const source = parse(readFileSync(filename, 'utf8'), { filename }).descriptor.template!.content
    const { code } = compileTemplate({ source, filename, id: 'auto-messages', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
    const render = new Function('Vue', ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText)(Vue)
    const app = Vue.createSSRApp({ setup: () => ({ ...state }), render })
    app.component('SharedRecordPage', Vue.defineComponent({ setup: (_, { slots }) => () => slots.default?.() }))
    app.component('SharedForbiddenState', () => null)
    app.component('InboxChannelAutomationForm', Vue.defineComponent({ props: ['kind'], setup: props => () => Vue.h('form', { 'data-kind': props.kind }) }))
    expect(await renderToString(app)).toContain(`data-kind="${kind}"`)
  })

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
