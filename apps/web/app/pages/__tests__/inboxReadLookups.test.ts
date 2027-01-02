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
