import { afterEach, describe, expect, it, vi } from 'vitest'
import { createSSRApp, effectScope, nextTick, ref, type EffectScope } from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import type { FinancePaymentRegister, FinancePaymentWithholdingPreview } from '@liwan/contracts'
import { useFinancePaymentWithholdingCheck } from '../useFinancePayments'

const scopes: EffectScope[] = []
const clients: QueryClient[] = []
afterEach(() => { scopes.splice(0).forEach(scope => scope.stop()); clients.splice(0).forEach(client => client.clear()); vi.unstubAllGlobals() })

const body = (amount: number, over: Partial<FinancePaymentRegister> = {}): FinancePaymentRegister => ({ invoice_ids: [10], amount, payment_date: '2026-12-16', journal_id: 3, ...over })
const answer = (amount: number, over: Partial<FinancePaymentWithholdingPreview> = {}): FinancePaymentWithholdingPreview => ({
  amount, net_amount: amount - 50, currency: 'SAR', blockers: [],
  withholding_lines: [{ tax: { id: 31, name: 'WHT' }, kind: 'D', base: amount, amount: 50, currency: 'SAR', stage: 'estimated' }],
  ...over,
})

interface Pending { body: FinancePaymentRegister; resolve: (value: unknown) => void; reject: (error: Error) => void }

/** An API whose answers the test releases by hand, in any order. The schema is not applied: the stub returns parsed data. */
function harness() {
  const pending: Pending[] = []
  const api = vi.fn((_url: string, options: { body: FinancePaymentRegister }) => new Promise((resolve, reject) => { pending.push({ body: options.body, resolve, reject }) }))
  vi.stubGlobal('useApi', () => ({ $api: api }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  clients.push(client)
  const app = createSSRApp({ render: () => null })
  app.use(VueQueryPlugin, { queryClient: client })
  const use = <T>(fn: () => T): T => { const scope = effectScope(); scopes.push(scope); return app.runWithContext(() => scope.run(fn)!) }
  const answerFor = (amount: number) => pending.find(item => item.body.amount === amount)!
  return { api, pending, use, answerFor }
}

describe('useFinancePaymentWithholdingCheck', () => {
  it('is checking from the moment the body changes, before the debounced request even starts', async () => {
    const view = harness()
    const current = ref<FinancePaymentRegister | null>(body(1000))
    const check = view.use(() => useFinancePaymentWithholdingCheck(current, () => true))
    expect(check.value.state).toBe('checking')
    expect(check.value.blocksRegistration).toBe(true)
    await expect.poll(() => view.api.mock.calls.length).toBe(1)
    view.answerFor(1000).resolve(answer(1000))
    await expect.poll(() => check.value.state).toBe('ready')
    expect(check.value.blocksRegistration).toBe(false)
    expect(check.value.preview?.net_amount).toBe(950)

    current.value = body(2000)
    await nextTick()
    // The 1,000 answer is still cached on screen's side, but it is not the answer for 2,000: nothing of it is exposed.
    expect(check.value.state).toBe('checking')
    expect(check.value.preview).toBeNull()
    expect(check.value.blocksRegistration).toBe(true)
  })

  it('ignores a late answer of an older body when the body changed again', async () => {
    const view = harness()
    const current = ref<FinancePaymentRegister | null>(body(1000))
    const check = view.use(() => useFinancePaymentWithholdingCheck(current, () => true))
    await expect.poll(() => view.api.mock.calls.length).toBe(1)
    current.value = body(2000)
    await expect.poll(() => view.api.mock.calls.length).toBe(2)
    // The 2,000 answer arrives first, the 1,000 one late: the late one is for another body and never shows.
    view.answerFor(2000).resolve(answer(2000))
    await expect.poll(() => check.value.state).toBe('ready')
    expect(check.value.preview?.amount).toBe(2000)
    view.answerFor(1000).resolve(answer(1000))
    await new Promise(resolve => setTimeout(resolve, 20))
    expect(check.value.preview?.amount).toBe(2000)
  })

  it('does not settle for the body being sent while the user types faster than the debounce', async () => {
    const view = harness()
    const current = ref<FinancePaymentRegister | null>(body(1000))
    const check = view.use(() => useFinancePaymentWithholdingCheck(current, () => true))
    await expect.poll(() => view.api.mock.calls.length).toBe(1)
    view.answerFor(1000).resolve(answer(1000))
    await expect.poll(() => check.value.state).toBe('ready')
    current.value = body(1200)
    current.value = body(1500)
    await nextTick()
    expect(check.value.state).toBe('checking')
    await expect.poll(() => view.api.mock.calls.length).toBe(2)
    expect(view.pending.at(-1)?.body.amount).toBe(1500)
  })

  it('treats a failed preview as blocking until a retry succeeds', async () => {
    const view = harness()
    const check = view.use(() => useFinancePaymentWithholdingCheck(() => body(1000), () => true))
    await expect.poll(() => view.api.mock.calls.length).toBe(1)
    view.answerFor(1000).reject(new Error('boom'))
    await expect.poll(() => check.value.state).toBe('failed')
    expect(check.value.blocksRegistration).toBe(true)
    expect(check.value.preview).toBeNull()
    check.value.retry()
    await expect.poll(() => view.api.mock.calls.length).toBe(2)
    expect(check.value.state).toBe('checking')
    view.pending[1]!.resolve(answer(1000))
    await expect.poll(() => check.value.state).toBe('ready')
    expect(check.value.blocksRegistration).toBe(false)
  })

  it('blocks on a refusal the answer carries', async () => {
    const view = harness()
    const check = view.use(() => useFinancePaymentWithholdingCheck(() => body(1000), () => true))
    await expect.poll(() => view.api.mock.calls.length).toBe(1)
    view.answerFor(1000).resolve(answer(1000, { withholding_lines: [], blockers: [{ code: 'withholding_required', details: { invoice_ids: [10], lines: { 10: [0] }, setup: [], full_amount: null, partner_ids: [] } }] }))
    await expect.poll(() => check.value.state).toBe('ready')
    expect(check.value.blocksRegistration).toBe(true)
  })

  it('shows nothing of an old vendor answer once the form turns into a customer receipt', async () => {
    const view = harness()
    const outbound = ref(true)
    const check = view.use(() => useFinancePaymentWithholdingCheck(() => body(1000), outbound))
    await expect.poll(() => view.api.mock.calls.length).toBe(1)
    view.answerFor(1000).resolve(answer(1000, { withholding_lines: [], blockers: [{ code: 'withholding_required', details: { invoice_ids: [10], lines: { 10: [0] }, setup: [], full_amount: null, partner_ids: [] } }] }))
    await expect.poll(() => check.value.blocksRegistration).toBe(true)

    outbound.value = false
    await nextTick()
    expect(check.value.state).toBe('off')
    expect(check.value.preview).toBeNull()
    expect(check.value.blocksRegistration).toBe(false)
    expect(view.api).toHaveBeenCalledTimes(1)
  })

  it('has no body, so nothing to check and nothing blocked, while the form is incomplete', () => {
    const view = harness()
    const check = view.use(() => useFinancePaymentWithholdingCheck(() => null, () => true))
    expect(check.value).toMatchObject({ state: 'idle', preview: null, blocksRegistration: false })
    expect(view.api).not.toHaveBeenCalled()
  })

  it('never reuses a cached answer when the same body comes back', async () => {
    const view = harness()
    const current = ref<FinancePaymentRegister | null>(body(1000))
    const check = view.use(() => useFinancePaymentWithholdingCheck(current, () => true))
    await expect.poll(() => view.api.mock.calls.length).toBe(1)
    view.answerFor(1000).resolve(answer(1000))
    await expect.poll(() => check.value.state).toBe('ready')
    current.value = body(2000)
    await expect.poll(() => view.api.mock.calls.length).toBe(2)
    current.value = body(1000)
    await expect.poll(() => view.api.mock.calls.length).toBe(3)
    expect(check.value.state).toBe('checking')
  })

  it('waits for hydration before asking', async () => {
    const view = harness()
    const hydrated = ref(false)
    const check = view.use(() => useFinancePaymentWithholdingCheck(() => body(1000), () => true, hydrated))
    await new Promise(resolve => setTimeout(resolve, 350))
    expect(view.api).not.toHaveBeenCalled()
    expect(check.value.blocksRegistration).toBe(true)
    hydrated.value = true
    await expect.poll(() => view.api.mock.calls.length).toBe(1)
  })
})
