import { afterEach, describe, expect, it, vi } from 'vitest'
import { ref, nextTick } from 'vue'
import { createBuyLinkFlow } from '../useBuyLink'
import { ApiError } from '../useApi'

const preview = { product_name: 'Service', min_quantity: 1, max_quantity: 5, expires_at: '2027-01-02T12:00:00Z', customer_bound: true }
const quote = { quote_token: 'quote-1234567890123456', product_name: 'Service', quantity: 2, total: 230, currency: 'SAR' }
function fixture() {
  const token = ref<unknown>('landing-token-1234567890')
  const api = vi.fn(async (path: string, options: any) => {
    const data = path.endsWith('/preview') ? preview : path.endsWith('/challenge') ? { challenge_id: 'd015bc78-a4dc-4b06-b73e-771133ac16cc', resend_after: 60 } : path.endsWith('/verify') ? { buyer_token: 'proof-1234567890123456' } : path.endsWith('/quote') ? quote : { path: '/pay/order/9?access_token=order-token-1234567890' }
    return options.schema.parse(data)
  })
  const flow = createBuyLinkFlow(token, api as never)
  const verified = async () => { await flow.load(); await flow.challenge('person@example.test'); await flow.verify('123456'); flow.quantity.value = 2; await flow.requestQuote() }
  return { token, api, flow, verified }
}
afterEach(() => vi.restoreAllMocks())
describe('buy-link flow', () => {
  it('verifies without creating an order, then sends only trusted tokens and the reviewed quantity', async () => {
    const { flow, api, verified } = fixture()
    await verified()
    expect(flow.preview.value).toEqual(preview)
    expect(flow.quote.value).toEqual(quote)
    expect(api.mock.calls.map(call => call[0])).toEqual(['/api/v1/public/payments/buy-links/preview', '/api/v1/public/payments/buy-links/challenge', '/api/v1/public/payments/buy-links/verify', '/api/v1/public/payments/buy-links/quote'])
    expect(await flow.confirm()).toBe('/pay/order/9?access_token=order-token-1234567890')
    expect(api.mock.calls.at(-1)![1].body).toEqual({ access_token: 'landing-token-1234567890', buyer_token: 'proof-1234567890123456', quote_token: 'quote-1234567890123456', quantity: 2 })
  })
  it('calls a link unavailable on any step the server says so, and never for a refused entry', async () => {
    const closed = new ApiError(422, 'invalid', 'Closed', undefined, { reason: 'buy_link_unavailable' })
    const opening = fixture()
    opening.api.mockRejectedValueOnce(new ApiError(422, 'invalid', 'No gateway'))
    await opening.flow.load()
    expect(opening.flow.unavailable.value).toBe(true)
    const wrongCode = fixture()
    await wrongCode.flow.load(); await wrongCode.flow.challenge('person@example.test')
    wrongCode.api.mockRejectedValueOnce(new ApiError(422, 'invalid', 'Wrong code'))
    await wrongCode.flow.verify('000000')
    expect(wrongCode.flow.unavailable.value).toBe(false)
    wrongCode.api.mockRejectedValueOnce(closed)
    await wrongCode.flow.verify('123456')
    expect(wrongCode.flow.unavailable.value).toBe(true)
    const confirming = fixture(); await confirming.verified()
    confirming.api.mockRejectedValueOnce(closed)
    expect(await confirming.flow.confirm()).toBeNull()
    expect(confirming.flow.unavailable.value).toBe(true)
  })
  it('re-quotes after a price change and requires another explicit confirmation', async () => {
    const { flow, api, verified } = fixture(); await verified()
    api.mockRejectedValueOnce(new ApiError(409, 'conflict', 'Changed', undefined, { reason: 'price_changed' }))
    expect(await flow.confirm()).toBeNull()
    expect(flow.priceChanged.value).toBe(true)
    expect(flow.quote.value).toEqual(quote)
    expect(api.mock.calls.filter(call => call[0].endsWith('/order'))).toHaveLength(1)
    expect(await flow.confirm()).toBe('/pay/order/9?access_token=order-token-1234567890')
  })
  it('discards stale confirmation even when fetching the new price fails', async () => {
    const { flow, api, verified } = fixture(); await verified()
    api.mockRejectedValueOnce(new ApiError(409, 'conflict', 'Changed', undefined, { reason: 'price_changed' }))
      .mockRejectedValueOnce(new ApiError(0, 'http_error', 'Offline'))
    expect(await flow.confirm()).toBeNull()
    expect(flow.quote.value).toBeNull()
    expect(flow.priceChanged.value).toBe(true)
    expect(await flow.confirm()).toBeNull()
    expect(api.mock.calls.filter(call => call[0].endsWith('/order'))).toHaveLength(1)
  })
  it('removes confirmation when quantity changes and refuses values outside server bounds', async () => {
    const { flow, api, verified } = fixture(); await verified()
    flow.quantity.value = 3
    expect(flow.quote.value).toBeNull()
    expect(await flow.confirm()).toBeNull()
    flow.quantity.value = 6; await flow.requestQuote()
    expect(api.mock.calls.filter(call => call[0].endsWith('/quote'))).toHaveLength(1)
  })
  it('retains the same quote for an uncertain order retry without inventing a new order target', async () => {
    const { flow, api, verified } = fixture(); await verified()
    api.mockRejectedValueOnce(new ApiError(0, 'http_error', 'Offline'))
    expect(await flow.confirm()).toBeNull()
    expect(flow.quote.value).toEqual(quote)
    expect(await flow.confirm()).toBe('/pay/order/9?access_token=order-token-1234567890')
    const orders = api.mock.calls.filter(call => call[0].endsWith('/order'))
    expect(orders[0]![1].body).toEqual(orders[1]![1].body)
  })
  it('clears all transient buyer state and rejects late responses on cancellation or token replacement', async () => {
    const { token, flow, api, verified } = fixture(); await verified()
    let finish!: (value: unknown) => void
    api.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const pending = flow.confirm()
    flow.cancel()
    finish({ path: '/pay/order/9?access_token=order-token-1234567890' })
    expect(await pending).toBeNull()
    expect(flow.preview.value).toBeNull(); expect(flow.quote.value).toBeNull(); expect(flow.verified.value).toBe(false)
    token.value = 'next-token-123456789012'; await nextTick(); await flow.load()
    expect(flow.verified.value).toBe(false)
    expect(api.mock.calls.at(-1)![1].body).toEqual({ access_token: 'next-token-123456789012' })
  })
  it('makes no request for malformed tokens and preserves disabled/expired refusal states', async () => {
    const { token, flow, api } = fixture()
    for (const bad of ['', ['a', 'b'], '../bad', 'a?b']) { token.value = bad; await flow.load() }
    expect(api).not.toHaveBeenCalled()
    token.value = 'valid-1234567890123456'
    const error = new ApiError(404, 'not_found', 'Unavailable')
    api.mockRejectedValueOnce(error); await flow.load()
    expect(flow.error.value).toBe(error); expect(flow.preview.value).toBeNull()
  })
})

it('normalizes Arabic and Persian verification codes and never follows a malformed order target', async () => {
  const { flow, api } = fixture()
  await flow.load(); await flow.challenge('person@example.test'); await flow.verify('١٢٣٤٥٦')
  expect(api.mock.calls.at(-1)![1].body.code).toBe('123456')
  flow.quantity.value = 2; await flow.requestQuote()
  api.mockImplementationOnce(async (_path, options) => options.schema.parse({ path: 'https://external.example/pay/order/9' }))
  expect(await flow.confirm()).toBeNull()
  expect(flow.error.value).toHaveProperty('name', 'ZodError')
})
