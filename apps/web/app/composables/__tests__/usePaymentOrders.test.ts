import { createApp, effectScope, nextTick, ref, type EffectScope } from 'vue'
import { onlineManager, QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { PaymentOrderDetailSchema, PaymentOrderListSchema, type PaymentOrderDetail } from '@liwan/contracts'
import { ApiError } from '../useApi'
import { paymentOrderKeys, usePaymentOrder, usePaymentOrders, useRecordPaymentRefund } from '../usePaymentOrders'

const ORDER: PaymentOrderDetail = {
  id: 7, number: 'S00007', customer: 'Payer', date: '2026-10-29T08:00:00Z', status: 'cancelled', needs_attention: false, currency: 'SAR',
  amount_total: 115, amount_due: 0, amount_received: 115, amount_to_refund: 115, expires_at: null, lines: [], transactions: [], partial_refunds: false,
}
const REFUNDED: PaymentOrderDetail = { ...ORDER, amount_received: 0, amount_to_refund: 0 }
const REFUND = { amount: 115, reference: 'PMB-R-1' }
const PARAMS = { limit: 20, offset: 0 } as const
const DETAIL = '/api/v1/payments/orders/7'

const api = vi.fn()
let scope: EffectScope
let client: QueryClient

/** Runs the composables on a real query cache, so what is fetched, kept and refetched is what the browser would do. */
function setup<T>(run: () => T, companyId = 5, capabilities = ['payments.orders.read', 'payments.refund']) {
  const me = ref({
    company: { id: companyId }, capabilities,
    platform: { readable_features: ['payments.enabled'], writable_features: ['payments.enabled'] },
  })
  vi.stubGlobal('useApi', () => ({ $api: api }))
  vi.stubGlobal('useMe', () => ({ me }))
  client = new QueryClient()
  scope = effectScope()
  const app = createApp({})
  app.use(VueQueryPlugin, { queryClient: client })
  return { result: app.runWithContext(() => scope.run(run)!), me }
}
const posts = () => api.mock.calls.filter(([, options]) => options.method === 'POST')
const reads = (path: string) => api.mock.calls.filter(([called, options]) => called === path && !options.method)

afterEach(() => {
  scope.stop()
  client.clear()
  onlineManager.setOnline(true)
  vi.unstubAllGlobals()
  api.mockReset()
})

describe('reading the orders', () => {
  it('reads a page through the contract and keeps one entry per company', async () => {
    api.mockResolvedValue({ items: [], total: 0 })
    const { me } = setup(() => usePaymentOrders({ refund_due: 'true', ...PARAMS }))
    await vi.waitFor(() => expect(api).toHaveBeenCalledTimes(1))
    expect(api).toHaveBeenCalledWith('/api/v1/payments/orders', { query: { refund_due: 'true', limit: 20, offset: 0 }, schema: PaymentOrderListSchema })
    me.value = { ...me.value, company: { id: 6 } }
    await vi.waitFor(() => expect(api).toHaveBeenCalledTimes(2))
    const keys = client.getQueryCache().getAll().map(query => query.queryKey)
    expect(keys).toEqual([5, 6].map(company => paymentOrderKeys.list(company, { refund_due: 'true', ...PARAMS })))
  })

  it('reads one order through the contract, and nothing while no order is named', async () => {
    api.mockResolvedValue(ORDER)
    const id = ref<number | null>(null)
    const { result } = setup(() => usePaymentOrder(id))
    await nextTick()
    expect(api).not.toHaveBeenCalled()
    id.value = 7
    await vi.waitFor(() => expect(result.data.value).toEqual(ORDER))
    expect(api).toHaveBeenCalledWith(DETAIL, { schema: PaymentOrderDetailSchema })
  })

  it('reads nothing without the capability', async () => {
    setup(() => [usePaymentOrders(PARAMS), usePaymentOrder(7)], 5, ['payments.refund'])
    await nextTick()
    expect(api).not.toHaveBeenCalled()
  })
})

describe('recording a refund', () => {
  const open = () => setup(() => ({ order: usePaymentOrder(7), refund: useRecordPaymentRefund() })).result
  const listKey = paymentOrderKeys.list(5, PARAMS)

  /** The record open on a loaded order, with a list page already in the cache. */
  async function opened(answer: () => Promise<unknown>) {
    api.mockImplementation((_path: string, options: { method?: string }) => options.method === 'POST' ? answer() : Promise.resolve(ORDER))
    const view = open()
    await vi.waitFor(() => expect(view.order.data.value).toEqual(ORDER))
    client.setQueryData(listKey, { items: [], total: 0 })
    return view
  }

  it('sends the body, shows the server\'s answer and marks the lists stale', async () => {
    const { order, refund } = await opened(async () => REFUNDED)
    await refund.mutateAsync({ id: 7, refund: { amount: 115, reference: ' PMB-R-1 ' } })
    expect(posts()).toEqual([[`${DETAIL}/refunds`, { method: 'POST', body: REFUND, schema: PaymentOrderDetailSchema }]])
    await vi.waitFor(() => expect(order.data.value).toEqual(REFUNDED))
    expect(client.getQueryState(listKey)?.isInvalidated).toBe(true)
    expect(reads(DETAIL)).toHaveLength(1)
  })

  it('never lets an older read bring the previous amounts back', async () => {
    const { order, refund } = await opened(async () => REFUNDED)
    let finishRead = (_order: PaymentOrderDetail) => {}
    api.mockImplementation((_path: string, options: { method?: string }) => options.method === 'POST'
      ? Promise.resolve(REFUNDED)
      : new Promise<PaymentOrderDetail>((resolve) => { finishRead = resolve }))
    void order.refetch()
    await vi.waitFor(() => expect(reads(DETAIL)).toHaveLength(2))
    await refund.mutateAsync({ id: 7, refund: REFUND })
    finishRead(ORDER)
    await new Promise(resolve => setTimeout(resolve, 5))
    expect(order.data.value).toEqual(REFUNDED)
  })

  it.each([
    ['amount', { amount: 0, reference: 'R' }],
    ['reference', { amount: 10, reference: ' ' }],
  ])('sends nothing when the contract refuses the %s', async (field, body) => {
    const { refund } = await opened(async () => REFUNDED)
    await expect(refund.mutateAsync({ id: 7, refund: body })).rejects.toMatchObject({ status: 422, field })
    expect(posts()).toHaveLength(0)
  })

  it.each([
    ['a conflict', new ApiError(409, 'conflict', 'x')],
    ['an uncertain result', new ApiError(0, 'http_error', 'offline')],
  ])('after %s reads the order again and never resends', async (_name, failure) => {
    const { order, refund } = await opened(async () => { throw failure })
    await expect(refund.mutateAsync({ id: 7, refund: REFUND })).rejects.toBe(failure)
    await vi.waitFor(() => expect(reads(DETAIL)).toHaveLength(2))
    expect(client.getQueryState(listKey)?.isInvalidated).toBe(true)
    expect(posts()).toHaveLength(1)
    expect(order.data.value).toEqual(ORDER)
  })

  it('is not held back while offline to leave by itself later', async () => {
    const failure = new ApiError(0, 'http_error', 'offline')
    const { refund } = await opened(async () => { throw failure })
    onlineManager.setOnline(false)
    await expect(refund.mutateAsync({ id: 7, refund: REFUND })).rejects.toBe(failure)
    onlineManager.setOnline(true)
    await new Promise(resolve => setTimeout(resolve, 5))
    expect(posts()).toHaveLength(1)
  })
})
