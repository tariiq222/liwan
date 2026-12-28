import { beforeEach, describe, expect, it, vi } from 'vitest'
import { PurchaseOrderListSchema, PurchaseOrderSchema } from '@liwan/contracts'

// vue-query is replaced by the options each composable hands it, so the request each one sends can be read and run.
const setQueryData = vi.fn()
const invalidateQueries = vi.fn()
vi.mock('@tanstack/vue-query', () => ({
  useQuery: (options: unknown) => options,
  useMutation: (options: unknown) => options,
  useQueryClient: () => ({ setQueryData, invalidateQueries }),
  keepPreviousData: 'keep',
}))

const $api = vi.fn()
const { usePurchaseOrders, usePurchaseOrder, useCreatePurchaseOrder, useUpdatePurchaseOrder, usePurchaseTransition, useRejectPurchaseOrder, useReceivePurchaseOrder, PURCHASE_TRANSITIONS } = await import('../usePurchaseOrders')

type Options = { queryFn: () => Promise<unknown>; queryKey: { value: readonly unknown[] }; enabled?: { value: boolean }; mutationFn: (args: unknown) => Promise<unknown>; onSuccess: (saved: { id: number }) => Promise<void>; onError: (failure: unknown, args: unknown) => Promise<void> }
const as = (value: unknown) => value as Options

beforeEach(() => {
  $api.mockReset()
  setQueryData.mockReset()
  invalidateQueries.mockReset()
  vi.stubGlobal('useApi', () => ({ $api }))
})

describe('purchase reads', () => {
  it('does not fetch the directory when its read gate is closed', () => {
    const state = { q: '', state: null, receipt: null, billing: null, page: 1 }
    expect(as(usePurchaseOrders(state, false)).enabled?.value).toBe(false)
    expect(as(usePurchaseOrders(state, true)).enabled?.value).toBe(true)
  })

  it('lists a page with its filters under the contract schema', async () => {
    const state = { q: 'x', state: 'confirmed' as const, receipt: null, billing: 'to_bill' as const, page: 2 }
    const query = as(usePurchaseOrders(state))
    await query.queryFn()
    expect($api).toHaveBeenCalledWith('/api/v1/purchase/orders', { query: { q: 'x', state: 'confirmed', billing_status: 'to_bill', limit: 25, offset: 25 }, schema: PurchaseOrderListSchema })
    expect(query.queryKey.value).toEqual(['purchase', 'list', state])
  })

  it('reads one order, and nothing without an id', async () => {
    const order = as(usePurchaseOrder(7))
    await order.queryFn()
    expect($api).toHaveBeenCalledWith('/api/v1/purchase/orders/7', { schema: PurchaseOrderSchema })
    expect(as(usePurchaseOrder(null)).enabled?.value).toBe(false)
  })
})

describe('purchase writes', () => {
  it('sends each write to its route with the contract schema', async () => {
    await as(useCreatePurchaseOrder()).mutationFn({ vendor_id: 3, lines: [] })
    expect($api).toHaveBeenLastCalledWith('/api/v1/purchase/orders', { method: 'POST', body: { vendor_id: 3, lines: [] }, schema: PurchaseOrderSchema })
    await as(useUpdatePurchaseOrder()).mutationFn({ id: 7, patch: { note: 'x', revision: 2 } })
    expect($api).toHaveBeenLastCalledWith('/api/v1/purchase/orders/7', { method: 'PATCH', body: { note: 'x', revision: 2 }, schema: PurchaseOrderSchema })
    await as(useRejectPurchaseOrder()).mutationFn({ id: 7, revision: 2, comment: 'no' })
    expect($api).toHaveBeenLastCalledWith('/api/v1/purchase/orders/7/approval/reject', { method: 'POST', body: { revision: 2, comment: 'no' }, schema: PurchaseOrderSchema })
    await as(useReceivePurchaseOrder()).mutationFn({ id: 7, receipt: { lines: [{ line_id: 1, quantity: 2 }], revision: 2 } })
    expect($api).toHaveBeenLastCalledWith('/api/v1/purchase/orders/7/receive', { method: 'POST', body: { lines: [{ line_id: 1, quantity: 2 }], revision: 2 }, schema: PurchaseOrderSchema })
  })

  it('sends every move to its own route with the revision read', async () => {
    const paths = { submit_approval: 'submit-approval', withdraw_approval: 'approval/withdraw', approve: 'approval/approve', confirm: 'confirm', cancel: 'cancel' }
    expect([...PURCHASE_TRANSITIONS].sort()).toEqual(Object.keys(paths).sort())
    for (const [transition, path] of Object.entries(paths)) {
      await as(usePurchaseTransition()).mutationFn({ id: 7, transition, revision: 5 })
      expect($api).toHaveBeenLastCalledWith(`/api/v1/purchase/orders/7/${path}`, { method: 'POST', body: { revision: 5 }, schema: PurchaseOrderSchema })
    }
  })

  it('replaces the record entry with the answer and refetches the lists; a refused write refetches the record', async () => {
    const write = as(usePurchaseTransition())
    await write.onSuccess({ id: 7 })
    expect(setQueryData).toHaveBeenCalledWith(['purchase', 'order', 7], { id: 7 })
    const { predicate } = invalidateQueries.mock.calls[0]![0] as { predicate: (query: { queryKey: readonly unknown[] }) => boolean }
    expect(predicate({ queryKey: ['purchase', 'list', {}] })).toBe(true)
    expect(predicate({ queryKey: ['purchase', 'order', 7] })).toBe(false)
    await write.onError(new Error('refused'), { id: 7 })
    expect(invalidateQueries).toHaveBeenLastCalledWith({ queryKey: ['purchase', 'order', 7] })
    await as(useCreatePurchaseOrder()).onError(new Error('refused'), {})
    expect(invalidateQueries).toHaveBeenCalledTimes(2)
  })
})
