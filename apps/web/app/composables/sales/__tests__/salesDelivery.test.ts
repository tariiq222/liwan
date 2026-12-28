import { beforeEach, describe, expect, it, vi } from 'vitest'
import { SalesOrderSchema } from '@liwan/contracts'
import { salesDeliveryErrorKey } from '../salesErrors'

const setQueryData = vi.fn()
const invalidateQueries = vi.fn()
vi.mock('@tanstack/vue-query', () => ({
  useMutation: (options: unknown) => options,
  useQueryClient: () => ({ setQueryData, invalidateQueries }),
}))

const $api = vi.fn()
const { useDeliverSalesOrder } = await import('../useSalesDelivery')

type Options = { mutationFn: (id: number) => Promise<unknown>; onSuccess: (saved: { id: number }) => Promise<void>; onError: (failure: unknown, id: number) => Promise<void> }

beforeEach(() => {
  $api.mockReset()
  setQueryData.mockReset()
  invalidateQueries.mockReset()
  vi.stubGlobal('useApi', () => ({ $api }))
})

describe('useDeliverSalesOrder', () => {
  it('posts the delivery request of the order and reads the order back', async () => {
    const mutation = useDeliverSalesOrder() as unknown as Options
    await mutation.mutationFn(7)
    expect($api).toHaveBeenCalledWith('/api/v1/sales/orders/7/deliveries', { method: 'POST', body: {}, schema: SalesOrderSchema })
  })

  it('replaces the cached order and refetches the order lists and the inventory lists after it', async () => {
    const mutation = useDeliverSalesOrder() as unknown as Options
    await mutation.onSuccess({ id: 7 })
    expect(setQueryData).toHaveBeenCalledWith(['sales', 'order', 7], { id: 7 })
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ['sales'], predicate: expect.any(Function) })
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ['inventory'] })
    const predicate = invalidateQueries.mock.calls[0]![0].predicate as (query: { queryKey: unknown[] }) => boolean
    expect(predicate({ queryKey: ['sales', 'list', {}] })).toBe(true)
    expect(predicate({ queryKey: ['sales', 'order', 7] })).toBe(false)
  })

  it('refetches the order after a refusal', async () => {
    const mutation = useDeliverSalesOrder() as unknown as Options
    await mutation.onError(new Error('x'), 7)
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ['sales', 'order', 7] })
  })
})

describe('salesDeliveryErrorKey', () => {
  it('names each refusal of the delivery in its own words', () => {
    expect(salesDeliveryErrorKey({ status: 422, code: 'order_not_confirmed' })).toBe('sales.delivery.errors.notConfirmed')
    expect(salesDeliveryErrorKey({ status: 422, code: 'delivery_off' })).toBe('sales.delivery.errors.off')
    expect(salesDeliveryErrorKey({ status: 422, code: 'order_locked' })).toBe('sales.delivery.errors.locked')
    expect(salesDeliveryErrorKey({ status: 422, code: 'nothing_to_deliver' })).toBe('sales.delivery.errors.nothingToDeliver')
    expect(salesDeliveryErrorKey({ status: 422, code: 'credit_limit_hold' })).toBe('sales.delivery.errors.creditLimitHold')
    expect(salesDeliveryErrorKey({ status: 403, code: 'forbidden' })).toBe('sales.delivery.errors.forbidden')
  })

  it('leaves every other refusal to the generic messages', () => {
    expect(salesDeliveryErrorKey({ status: 409, code: 'conflict' })).toBeNull()
    expect(salesDeliveryErrorKey({ status: 422, code: 'invalid' })).toBeNull()
    expect(salesDeliveryErrorKey({ status: 403, code: 'feature_not_included' })).toBeNull()
    expect(salesDeliveryErrorKey(null)).toBeNull()
  })
})
