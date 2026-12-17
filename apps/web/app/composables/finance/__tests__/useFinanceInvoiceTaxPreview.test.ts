import { afterEach, describe, expect, it, vi } from 'vitest'
import { createSSRApp, effectScope, nextTick, ref, type EffectScope } from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import type { FinanceInvoiceTaxPreview, FinanceInvoiceTaxPreviewRequest } from '@liwan/contracts'
import { useFinanceInvoiceTaxPreview } from '../useFinanceInvoices'

const scopes: EffectScope[] = []
afterEach(() => { scopes.splice(0).forEach(scope => scope.stop()); vi.unstubAllGlobals() })

const request = (price: number, partner = 9): FinanceInvoiceTaxPreviewRequest => ({ move_type: 'in_invoice', partner_id: partner, lines: [{ quantity: 1, price_unit: price, discount: 0 }] })
const answer = (price: number): FinanceInvoiceTaxPreview => ({
  fiscal_position: null, currency: 'SAR',
  lines: [{ taxes: [{ id: 1, name: 'VAT', withholding: null }], untaxed: price, tax: 0, total: price }],
  withholding: { mode: 'suggest', applicable: true, options: [], missing_line_indexes: [] },
})

function harness() {
  const pending = new Map<number, { resolve: (value: unknown) => void; reject: (error: Error) => void }>()
  const api = vi.fn((_url: string, options: { body: FinanceInvoiceTaxPreviewRequest }) => new Promise((resolve, reject) => { pending.set(options.body.lines[0]!.price_unit!, { resolve, reject }) }))
  vi.stubGlobal('useApi', () => ({ $api: api }))
  vi.stubGlobal('useMe', () => ({ me: ref({ id: 7, company: { id: 3 } }) }))
  vi.stubGlobal('useNuxtApp', () => ({ $financeIdentityGeneration: ref(0) }))
  const app = createSSRApp({ render: () => null })
  app.use(VueQueryPlugin, { queryClient: new QueryClient({ defaultOptions: { queries: { retry: false } } }) })
  const use = <T>(fn: () => T): T => { const scope = effectScope(); scopes.push(scope); return app.runWithContext(() => scope.run(fn)!) }
  return { api, pending, use }
}

describe('useFinanceInvoiceTaxPreview', () => {
  it('holds no answer of a previous request: not while the next one loads, not when it fails, not when the request empties', async () => {
    const view = harness()
    const current = ref<FinanceInvoiceTaxPreviewRequest | null>(request(100))
    const query = view.use(() => useFinanceInvoiceTaxPreview(current))
    await expect.poll(() => view.api.mock.calls.length).toBe(1)
    view.pending.get(100)!.resolve(answer(100))
    await expect.poll(() => query.data.value?.lines[0]?.untaxed).toBe(100)

    current.value = request(200)
    await nextTick()
    expect(query.data.value).toBeUndefined()
    await expect.poll(() => view.api.mock.calls.length).toBe(2)
    view.pending.get(200)!.reject(new Error('refused'))
    await expect.poll(() => query.isError.value).toBe(true)
    expect(query.data.value).toBeUndefined()

    current.value = null
    await nextTick()
    expect(query.data.value).toBeUndefined()
  })

  it('drops the answer of another vendor at once', async () => {
    const view = harness()
    const current = ref<FinanceInvoiceTaxPreviewRequest | null>(request(100, 9))
    const query = view.use(() => useFinanceInvoiceTaxPreview(current))
    await expect.poll(() => view.api.mock.calls.length).toBe(1)
    view.pending.get(100)!.resolve(answer(100))
    await expect.poll(() => query.data.value).toBeDefined()
    current.value = request(100, 10)
    await nextTick()
    expect(query.data.value).toBeUndefined()
  })
})
