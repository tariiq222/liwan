import { resolve } from 'node:path'
import * as Vue from 'vue'
import { expect, it, vi } from 'vitest'
import { BuyLinkChallengeRequestSchema } from '@liwan/contracts'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'

const section = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('section', slots.default?.()) })
const button = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('button', attrs, String(attrs.label)) })
const input = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('input', attrs) })
async function render(state: Record<string, unknown>, hydrated = true) {
  const defaults = {
    preview: { product_name: 'خدمة', customer_bound: true, min_quantity: 1, max_quantity: 8, expires_at: '2027-01-01T10:00:00Z' },
    quote: null, quantity: 1, verified: false, challengeId: null, resendAt: 0, loading: false, busy: false, error: null, unavailable: false, priceChanged: false, validQuantity: true,
  }
  const flow = Object.fromEntries(Object.entries({ ...defaults, ...state }).map(([key, value]) => [key, Vue.ref(value)]))
  return renderShared(resolve(import.meta.dirname, '../BuyPanel.vue'), { token: 'landing-secret-1234567890' }, {}, {
    hydrated,
    globals: { navigateTo: vi.fn() },
    modules: {
      '@liwan/contracts': { BuyLinkChallengeRequestSchema },
      '@/composables/useBuyLink': { normalizeBuyCode: (value: string) => value, useBuyLink: () => ({ ...flow, load: vi.fn(), challenge: vi.fn(), verify: vi.fn(), requestQuote: vi.fn(), confirm: vi.fn(), cancel: vi.fn(), resetBuyer: vi.fn() }) },
      '@/composables/paymentPay': { formatPayDateTime: (value: string) => value, formatPayAmount: (value: number) => String(value), isInvalidLink: (error: any) => error?.status === 404 },
    },
    stubs: { SharedFormSection: section, SharedPropertyRow: section, SharedLoadingSkeleton: section, UFormField: section, UInput: input, UInputNumber: input, UButton: button },
  })
}
it('offers email verification without disclosing customer identity or any token', async () => {
  const html = await render({})
  expect(html).toContain('payments.buy.boundHint')
  expect(html).toContain('type="email"')
  expect(html).not.toContain('landing-secret')
  expect(html).not.toContain('payments.buy.confirm')
})
it('shows the one-time code step and locks its controls until hydration', async () => {
  const html = await render({ challengeId: 'challenge-secret' }, false)
  expect(html).toContain('autocomplete="one-time-code"')
  expect(html).toContain('disabled')
  expect(html).not.toContain('challenge-secret')
})
it('shows the newly quoted total and an explicit confirmation after a changed price', async () => {
  const html = await render({ verified: true, quantity: 2, priceChanged: true, quote: { product_name: 'خدمة', quantity: 2, total: 230, currency: 'SAR', quote_token: 'quote-secret' } })
  expect(html).toContain('payments.buy.priceChanged')
  expect(html).toContain('payments.buy.confirm')
  expect(html).not.toContain('quote-secret')
  expect(html).not.toContain('type="email"')
})
it('shows expired or disabled links as unusable with no verification controls', async () => {
  const html = await render({ preview: null, error: { status: 404 } })
  expect(html).toContain('payments.pay.states.invalidLink.title')
  expect(html).not.toContain('type="email"')
})
it.each([
  ['on opening', { preview: null }],
  ['after the email', { challengeId: 'challenge-secret' }],
  ['on confirming', { verified: true, quote: { product_name: 'خدمة', quantity: 1, total: 115, currency: 'SAR', quote_token: 'quote-secret' } }],
])('says %s that the link sells nothing now, and offers no retry or step', async (_, state) => {
  const html = await render({ ...state, unavailable: true, error: { status: 422 } })
  expect(html).toContain('payments.buy.unavailable')
  for (const absent of ['payments.buy.failed', 'payments.pay.retry', 'type="email"', 'one-time-code', 'payments.buy.confirm']) expect(html).not.toContain(absent)
})
it('keeps the steps of an opened link when the server refuses an entry', async () => {
  const html = await render({ challengeId: 'challenge-secret', error: { status: 422 } })
  expect(html).toContain('payments.buy.failed')
  expect(html).toContain('autocomplete="one-time-code"')
  expect(html).not.toContain('payments.buy.unavailable')
})
