import { resolve } from 'node:path'
import * as Vue from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as contracts from '@liwan/contracts'
import type { PaymentOrderDetail } from '@liwan/contracts'
import { createHostNode, findNode, findNodes, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import * as calendarDate from '@liwan/ui/app/composables/calendarDate'
import { errorStateKind } from '@liwan/ui/app/utils/errorState'
import * as pageHeaderTag from '@liwan/ui/app/utils/pageHeaderTag'
import * as adminSettingsPaths from '../../../../../composables/adminSettingsPaths'
import * as paymentOrders from '../../../../../composables/paymentOrders'
import * as orderQueries from '../../../../../composables/usePaymentOrders'
import { ApiError } from '../../../../../composables/useApi'
import * as accessPolicy from '../../../../../utils/accessPolicy'
import * as formatCurrency from '../../../../../utils/formatCurrency'
import * as routeQuery from '../../../../../utils/routeQuery'

const ORDER: PaymentOrderDetail = {
  id: 103, number: 'S00103', customer: 'Sara', date: '2026-12-30T09:00:00Z', status: 'cancelled', needs_attention: true, currency: 'SAR',
  amount_total: 150, amount_due: 0, amount_received: 150, amount_to_refund: 150, expires_at: null, lines: [], partial_refunds: false,
  transactions: [{ id: 1, kind: 'payment', state: 'done', amount: 150, provider: 'Paymob', reference: 'PMB-1', date: '2026-12-30T09:05:00Z' }],
}
const REFUNDED: PaymentOrderDetail = {
  ...ORDER, amount_received: 0, amount_to_refund: 0,
  transactions: [...ORDER.transactions, { id: 2, kind: 'refund', state: 'done', amount: 150, provider: 'Paymob', reference: 'PMB-R-1', date: '2027-01-02T09:00:00Z' }],
}

const slotted = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
const nothing = Vue.defineComponent({ inheritAttrs: false, render: () => null })
type RecordProps = { title: string; tags: { label: string }[]; backTo: string; loading: boolean; error: unknown; keepContent: boolean }
let record: RecordProps
const STUBS: Record<string, Vue.Component> = {
  ...Object.fromEntries(['SharedPropertiesPanel', 'SharedPropertyRow', 'SharedRecordSection', 'SharedFormField'].map(name => [name, slotted])),
  ...Object.fromEntries(['SharedInvoiceLines', 'SharedStatusBadge', 'SharedUnsavedChanges', 'UAlert', 'UButton'].map(name => [name, nothing])),
  SharedForbiddenState: Vue.defineComponent({ setup: () => () => Vue.h('p', { 'data-testid': 'forbidden' }) }),
  // As the shared record page does: the body stays through a failed reload, and never behind a 403 or a 404.
  SharedRecordPage: Vue.defineComponent({
    props: ['title', 'tags', 'backTo', 'backLabel', 'loading', 'error', 'keepContent'],
    setup: (props, { slots }) => () => {
      record = { ...props } as RecordProps
      const kept = props.keepContent && !['forbidden', 'notFound'].includes(errorStateKind(props.error))
      return Vue.h('main', (!props.error && !props.loading) || kept ? slots.default?.() : [])
    },
  }),
  SharedDataTable: Vue.defineComponent({
    props: ['rows'],
    setup: (props, { slots }) => () => Vue.h('div', props.rows.map((row: object) => Vue.h('div', Object.values(slots).map(cell => cell!({ row: { original: row } }))))),
  }),
  UInput: Vue.defineComponent({
    inheritAttrs: false,
    emits: ['update:modelValue'],
    setup: (_, { attrs, emit }) => () => Vue.h('input', { ...attrs, onType: (value: string) => emit('update:modelValue', value) }),
  }),
}

const api = vi.fn()
let app: Vue.App<HostNode>
let host: HostNode
let client: QueryClient

/** Opens the address the way a direct link does: the page reads the order itself. */
function open(id: string, { query = {}, capabilities = ['payments.orders.read', 'payments.refund'] }: { query?: Record<string, string>; capabilities?: string[] } = {}) {
  const me = Vue.ref({ company: { id: 5 }, capabilities, platform: { readable_features: ['payments.enabled'], writable_features: ['payments.enabled'] } })
  vi.stubGlobal('useApi', () => ({ $api: api }))
  vi.stubGlobal('useMe', () => ({ me }))
  const globals = {
    useI18n: () => ({ t: (key: string, params?: Record<string, unknown>) => params ? `${key} ${Object.values(params).join(' ')}` : key, locale: Vue.ref('en') }),
    useRoute: () => ({ path: `/settings/apps/payments/orders/${id}`, params: { id }, query }),
    useAccess: () => ({ can: (capability: string) => accessPolicy.canReach(me.value, capability) }),
    useMe: () => ({ me }),
    useToast: () => ({ add: vi.fn() }),
  }
  const modules: Record<string, unknown> = {
    '@liwan/contracts': contracts,
    '@liwan/ui/app/composables/calendarDate': calendarDate,
    '@liwan/ui/app/utils/formErrors': { focusFormField: () => false },
    '@liwan/ui/app/utils/pageHeaderTag': pageHeaderTag,
    '@/composables/adminSettingsPaths': adminSettingsPaths,
    '@/composables/paymentOrders': paymentOrders,
    '@/composables/useApi': { ApiError },
    '@/composables/usePaymentOrders': orderQueries,
    '@/utils/accessPolicy': accessPolicy,
    '@/utils/formatCurrency': formatCurrency,
    '@/utils/routeQuery': routeQuery,
  }
  const components = resolve(import.meta.dirname, '../../../../../components/payments')
  for (const name of ['PaymentOrderRefundForm', 'PaymentOrderDetail']) {
    modules[`@/components/payments/${name}.vue`] = { __esModule: true, default: loadShared(resolve(components, `${name}.vue`), { globals, modules }) }
  }
  client = new QueryClient()
  app = hostRenderer.createApp(loadShared(resolve(import.meta.dirname, '../orders/[id].vue'), { globals, modules }))
  app.use(VueQueryPlugin, { queryClient: client })
  for (const [name, stub] of Object.entries(STUBS)) app.component(name, stub)
  host = createHostNode()
  app.mount(host)
}

const node = (id: string) => findNode(host, candidate => candidate.props['data-testid'] === id)
const count = (id: string) => findNodes(host, candidate => candidate.props['data-testid'] === id).length

afterEach(() => {
  app.unmount()
  client.clear()
  vi.unstubAllGlobals()
  api.mockReset()
})

describe('the record of an online order', () => {
  it('opens from a direct link with its number, status and review mark', async () => {
    api.mockResolvedValue(ORDER)
    open('103')
    expect(record.loading).toBe(true)
    await vi.waitFor(() => expect(node('payment-order-refund-form')).toBeTruthy())
    expect(api.mock.calls[0]![0]).toBe('/api/v1/payments/orders/103')
    expect(record.title).toBe('payments.onlineOrders.detail.title S00103')
    expect(record.tags.map(tag => tag.label)).toEqual(['payments.onlineOrders.status.cancelled', 'payments.onlineOrders.needsAttention'])
  })

  it('goes back to the list with its filters and page, and with nothing else', () => {
    api.mockResolvedValue(ORDER)
    open('103', { query: { refund_due: 'true', needs_attention: 'false', state: 'cancelled', page: '2', other: 'x' } })
    expect(record.backTo).toBe('/settings/apps/payments/orders?refund_due=true&needs_attention=false&state=cancelled&page=2')
  })

  it('goes back to the plain list from a direct link', () => {
    api.mockResolvedValue(ORDER)
    open('103')
    expect(record.backTo).toBe('/settings/apps/payments/orders')
  })

  it('shows not found for an order the server does not know', async () => {
    api.mockRejectedValue(new ApiError(404, 'not_found', 'x'))
    open('999')
    await vi.waitFor(() => expect(errorStateKind(record.error)).toBe('notFound'))
  })

  it.each(['abc', '0', '-3', '1.5'])('shows not found for the address %s without asking the server', async (id) => {
    open(id)
    await Vue.nextTick()
    expect(errorStateKind(record.error)).toBe('notFound')
    expect(api).not.toHaveBeenCalled()
  })

  it('shows the forbidden state without the capability to read orders', async () => {
    open('103', { capabilities: ['payments.refund'] })
    await Vue.nextTick()
    expect(node('forbidden')).toBeTruthy()
    expect(api).not.toHaveBeenCalled()
  })

  it('adds a recorded refund to the money moves and drops the refund block when nothing is due', async () => {
    api.mockImplementation(async (_path: string, options: { method?: string }) => options.method === 'POST' ? REFUNDED : ORDER)
    open('103')
    await vi.waitFor(() => expect(node('payment-order-refund-form')).toBeTruthy())
    expect(count('payment-order-move-refund')).toBe(0)
    ;(node('payment-order-refund-reference')!.props.onType as (value: string) => void)('PMB-R-1')
    await Vue.nextTick()
    ;(node('payment-order-refund-form')!.props.onSubmit as (event: object) => void)({ preventDefault: () => undefined })
    await vi.waitFor(() => expect(count('payment-order-move-refund')).toBe(1))
    expect(node('payment-order-refund')).toBeUndefined()
  })

  it('keeps the form and what was typed when reading the order again fails', async () => {
    api.mockResolvedValueOnce(ORDER).mockRejectedValue(new ApiError(0, 'http_error', 'offline'))
    open('103')
    await vi.waitFor(() => expect(node('payment-order-refund-form')).toBeTruthy())
    const reference = () => node('payment-order-refund-reference')!
    ;(reference().props.onType as (value: string) => void)('PMB-R-2')
    await client.invalidateQueries()
    await vi.waitFor(() => expect(record.error).toBeTruthy())
    expect(reference().props.modelValue).toBe('PMB-R-2')
  })
})
