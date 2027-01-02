import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import * as contracts from '@liwan/contracts'
import * as formatDate from '@liwan/ui/app/utils/formatDate'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import { isVendorSupportSession, sessionCustomerCapabilities } from '../../utils/customerCapabilities'
import * as routeQuery from '../../utils/routeQuery'

// The storage page over the same capabilities: only the role and the commercial mode differ.
const box = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', Object.values(slots).flatMap(slot => slot?.({}) ?? [])) })

function render(role: string, mode: 'saas' | 'non_saas') {
  const me = { id: 7, role, tz: 'Asia/Riyadh', company: { id: 1 }, capabilities: ['settings.subscription.manage', 'settings.company.manage'], is_root_company: true, read_only: false, commercial: { mode } }
  return renderShared(resolve(import.meta.dirname, '../settings/system/storage.vue'), {}, {}, {
    globals: {
      useMe: () => ({ me: Vue.ref(me) }), useAccess: () => ({ can: () => true }), useApi: () => ({}), useRecordLink: () => () => null,
      useRoute: () => ({ query: {} }), useRouter: () => ({}),
    },
    modules: {
      '@tanstack/vue-query': { useQuery: () => ({ data: Vue.ref(undefined), error: Vue.ref(null), isLoading: Vue.ref(false), isFetching: Vue.ref(false) }) },
      '@liwan/contracts': contracts, '@liwan/ui/app/utils/formatDate': formatDate, '@/utils/routeQuery': routeQuery,
      '@/composables/useSubscription': { useCustomerCapabilities: () => ({ can: (capability: string) => (sessionCustomerCapabilities(me) as string[]).includes(capability), vendorSupport: Vue.ref(isVendorSupportSession(me)) }) },
    },
    stubs: {
      SharedListPage: box, SharedListCard: box, SharedDataTable: Vue.defineComponent({ render: () => null }), SharedSegmentedControl: Vue.defineComponent({ render: () => null }),
      SubscriptionSupportNotice: Vue.defineComponent({ setup: () => () => Vue.h('i', { 'data-support-notice': '' }) }),
    },
  })
}

describe('buying storage from the storage page', () => {
  it('is offered to the administrator and explained to vendor support', async () => {
    const administrator = await render('admin', 'saas')
    expect(administrator).toContain('href="/subscription/change"'); expect(administrator).not.toContain('data-support-notice')
    const support = await render('vendor', 'saas')
    expect(support).not.toContain('href="/subscription/change"'); expect(support).toContain('data-support-notice')
  })
  it('is not mentioned where nothing is bought', async () => {
    for (const role of ['admin', 'vendor']) {
      const html = await render(role, 'non_saas')
      expect(html).not.toContain('href="/subscription/change"'); expect(html).not.toContain('data-support-notice')
    }
  })
})
