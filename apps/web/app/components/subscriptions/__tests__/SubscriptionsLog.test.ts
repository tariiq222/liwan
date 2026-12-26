import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { formatDate, formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as status from '../../../composables/subscriptions/subscriptionsStatus'

const filename = resolve(import.meta.dirname, '../SubscriptionsLog.vue')
const section = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { slots }) => () => Vue.h('section', slots.default?.()),
})
const none = Vue.defineComponent({ inheritAttrs: false, setup: () => () => null })
const base = { at: '2026-12-01T09:00:00Z', trigger: 'system', user: null, reason: null, old_date: null, new_date: null }

async function render(items: unknown[]) {
  const query = { data: Vue.ref({ items, total: items.length }), error: Vue.ref(null), isPending: Vue.ref(false), isFetching: Vue.ref(false), refetch: vi.fn() }
  const html = await renderShared(filename, { subscriptionId: 1 }, {}, {
    messages: {
      'subscriptions.delivery.pending': 'Waiting',
      'subscriptions.delivery.failed': 'Failed',
      'subscriptions.delivery.reasons.catalog_missing': 'The catalog is missing',
    },
    modules: {
      '@liwan/ui/app/utils/formatDate': { formatDate, formatDateTime },
      '@/composables/subscriptions/subscriptionsStatus': status,
      '@/composables/subscriptions/useSubscriptions': { SUBSCRIPTION_LOG_PAGE_SIZE: 20, useSubscriptionLog: () => query },
    },
    stubs: { SharedRecordSection: section, SharedPageState: none, SharedListFooter: none },
  })
  return html.replace(/[\u2066\u2069]/g, '')
}

describe('SubscriptionsLog', () => {
  it('words the states and the reason of a delivery row', async () => {
    const html = await render([{ ...base, id: 1, kind: 'delivery', from_status: 'pending', to_status: 'failed', detail: 'catalog_missing' }])
    expect(html).toContain('Waiting → Failed')
    expect(html).toContain('The catalog is missing')
    expect(html).not.toContain('catalog_missing')
  })

  it('prints the detail of any other row as it is', async () => {
    const html = await render([{ ...base, id: 2, kind: 'line', from_status: null, to_status: null, detail: 'catalog_missing' }])
    expect(html).toContain('<bdi dir="ltr">catalog_missing</bdi>')
  })
})
