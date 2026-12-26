import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'

// The vendor support account opens a sent quotation billed by another application: the server withholds confirm, send, cancel
// and reopen, and the page says why and offers no customer link, the one action it decides by itself.
const PAGE = resolve(import.meta.dirname, '..', '[id].vue')
const ACTIONS = { edit: false, confirm: true, cancel: true, reopen: true, lock: false, unlock: false, duplicate: true, assign: true, send: true }
const ORDER = {
  id: 7, number: 'S00007', state: 'sent', locked: false, expired: false, source: 'staff', customer_answer: null,
  salesperson: { id: 2, name: 'Maha', user_id: 2 }, actions: ACTIONS, resend_refused: false, support_refused: false,
}
const COMMITTING = ['shareLink', 'confirm', 'sendAgain', 'cancel', 'backToDraft'].map(name => `sales.actions.${name}`)
const WITHHELD = { ...ORDER, actions: { ...ACTIONS, confirm: false, cancel: false, reopen: false, send: false }, support_refused: true }

const block = Vue.defineComponent({ inheritAttrs: false, setup(_, { slots }) { return () => Vue.h('div', [slots.actions?.(), slots.default?.(), slots.aside?.()]) } })
const rowActions = Vue.defineComponent({ props: { actions: { type: Array, required: true } }, setup(props) { return () => Vue.h('ul', (props.actions as { label: string }[]).map(action => Vue.h('li', action.label))) } })
const component = { __esModule: true, default: block }
const mutation = () => ({ mutateAsync: async () => undefined, isPending: Vue.ref(false), variables: Vue.ref(undefined) })
const SECTIONS = ['CustomerAnswer', 'OrderAssign', 'OrderDelivery', 'OrderDetails', 'OrderInvoiceForm', 'OrderInvoicing', 'OrderLinesPanel', 'OrderOpportunity', 'OrderPayment', 'OrderRefund', 'OrderSubscription', 'OrderSubscriptionForm']

const render = (order: typeof ORDER) => renderShared(PAGE, {}, {}, {
  modules: {
    ...Object.fromEntries(SECTIONS.map(name => [`@/components/sales/Sales${name}.vue`, component])),
    '@liwan/ui/app/utils/statusTone': { STATUS_COLOR: {} },
    '@/utils/recordListOrigin': { owningListBack: () => '/sales', recordChildTo: (path: string) => path },
    '@/utils/routePath': { normalizedPath: (path: string) => path },
    '@/utils/formFeedback': { saveErrorMessage: () => 'error' },
    '@/utils/salesInvoicing': { salesInvoicePath: () => '/finance' },
    '@/composables/useApi': { ApiError: class ApiError extends Error {} },
    '@/components/sales/salesStatus': { SALES_STATE_TONE: {} },
    '@/composables/sales/salesErrors': { salesRefusalKey: () => null },
    '@/composables/sales/useSalesOrders': {
      useSalesOrder: () => ({ data: Vue.ref(order), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: () => undefined }),
      useSalesTransition: mutation, useDuplicateSalesOrder: mutation, useShareSalesOrderLink: mutation,
    },
    '@/composables/sales/useSalesSubscriptionTerms': {
      useSalesSubscriptionTerms: () => ({ data: Vue.ref(null), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: () => undefined }),
    },
  },
  globals: {
    useRoute: () => ({ params: { id: '7' }, path: '/sales/7', query: {}, hash: '' }),
    useRecordListPaths: () => Vue.ref(['/sales']),
    useAccess: () => ({ can: () => true }),
    useMe: () => ({ me: Vue.ref({ id: 9, company: { id: 1 } }) }),
    useToast: () => ({ add: () => undefined }),
    navigateTo: () => undefined,
  },
  stubs: { SharedRecordPage: block, SharedRecordSection: block, SharedInlineConfirm: block, SharedRowActions: rowActions, UInput: block, NuxtPage: block },
})

describe('a quotation withheld from the vendor support account', () => {
  it('says why and offers neither the customer link nor a committing action', async () => {
    const html = await render(WITHHELD)
    expect(html).toContain('data-testid="sales-support-refused"')
    expect(html).toContain('sales.record.supportRefused')
    for (const offered of COMMITTING) expect(html).not.toContain(offered)
    expect(html).toContain('sales.actions.duplicate')
  })

  it('offers them all, and no notice, to anyone else', async () => {
    const html = await render(ORDER)
    expect(html).not.toContain('sales-support-refused')
    for (const offered of COMMITTING) expect(html).toContain(offered)
  })
})
