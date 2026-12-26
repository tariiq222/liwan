import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { formatDate, formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import { signedContract } from '../../../../stories/subscriptions/subscriptionsFixtures'
import { ApiError } from '../../../composables/useApi'
import { isContractHiddenError, subscriptionContractPdfPath } from '../../../composables/subscriptions/useSubscriptionContract'
import { formatCurrency } from '../../../utils/formatCurrency'

const filename = resolve(import.meta.dirname, '../SubscriptionsContract.vue')
const section = Vue.defineComponent({
  inheritAttrs: false,
  props: ['title'],
  setup: (props, { attrs, slots }) => () => Vue.h('section', { 'data-testid': attrs['data-testid'] }, [props.title, slots.actions?.(), slots.default?.()]),
})
const row = Vue.defineComponent({
  inheritAttrs: false,
  props: ['label', 'value'],
  setup: (props, { attrs, slots }) => () => Vue.h('div', { 'data-testid': attrs['data-testid'] }, [props.label, ' ', props.value, slots.default?.()]),
})
const badge = Vue.defineComponent({
  inheritAttrs: false,
  props: ['label', 'tone'],
  setup: (props, { attrs }) => () => Vue.h('span', { 'data-testid': attrs['data-testid'], 'data-tone': props.tone }, props.label),
})
const link = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => Vue.h('a', { 'data-testid': attrs['data-testid'], href: attrs.to }, slots.default?.()),
})
const button = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs }) => () => Vue.h(attrs.href ? 'a' : 'button', { 'data-testid': attrs['data-testid'], href: attrs.href }, String(attrs.label ?? '')),
})
const pageState = Vue.defineComponent({
  inheritAttrs: false,
  props: ['error'],
  setup: props => () => props.error ? Vue.h('div', { 'data-testid': 'contract-error' }, String(props.error)) : null,
})

interface Setup { read?: boolean; data?: unknown; error?: unknown; subscriptionId?: number }
async function render(setup: Setup = {}) {
  const { read = true, error = null, subscriptionId = 1 } = setup
  const data = 'data' in setup ? setup.data : signedContract
  const query = { data: Vue.ref(data), error: Vue.ref(error), refetch: vi.fn() }
  const useContract = vi.fn((_id: unknown, _enabled: Vue.MaybeRefOrGetter<boolean>) => query)
  const html = await renderShared(filename, { subscriptionId }, {}, {
    modules: {
      '@liwan/ui/app/utils/formatDate': { formatDate, formatDateTime },
      '@/utils/formatCurrency': { formatCurrency },
      '@/composables/subscriptions/useSubscriptionContract': {
        isContractHiddenError,
        subscriptionContractPdfPath,
        useSubscriptionContractAccess: () => Vue.ref(read),
        useSubscriptionContract: useContract,
      },
    },
    stubs: {
      SharedRecordSection: section,
      SharedPropertyRow: row,
      SharedStatusBadge: badge,
      SharedPageState: pageState,
      NuxtLink: link,
      UButton: button,
    },
  })
  return { html: html.replace(/[\u2066\u2069]/g, ''), useContract }
}

describe('SubscriptionsContract', () => {
  it('shows the signed quotation link, as-signed terms, totals, customer answer and PDF download link', async () => {
    const { html } = await render({ subscriptionId: 9 })
    expect(html).toContain('data-testid="subscriptions-contract"')
    expect(html).toContain('subscriptions.contract.title')
    expect(html).toMatch(/<a data-testid="subscriptions-contract-order-link" href="\/sales\/42"/)
    expect(html).toContain('S00042')
    expect(html).toContain('subscriptions.contract.cycle')
    expect(html).toContain('subscriptions.cycle.monthly')
    expect(html).toContain('subscriptions.contract.firstBillingDay')
    expect(html).toContain('01/01/2027')
    expect(html).toContain('subscriptions.contract.total')
    expect(html).toContain(formatCurrency(1495, 'SAR', 'ar'))
    expect(html).toContain('subscriptions.contract.prepaid')
    expect(html).toContain('data-testid="subscriptions-contract-answer"')
    expect(html).toContain('data-tone="success"')
    expect(html).toContain('subscriptions.contract.answers.accepted')
    expect(html).toContain(formatDateTime(signedContract.answered_at).replace(/[\u2066\u2069]/g, ''))
    expect(html).toContain('منى العتيبي')
    expect(html).toContain('subscriptions.contract.signatureMethods.drawn')
    expect(html).toMatch(/<a data-testid="subscriptions-contract-pdf" href="\/api\/v1\/subscriptions\/9\/contract\/pdf"/)
  })

  it('shows typed signature method and omits signature rows when unsigned', async () => {
    const typed = await render({ data: { ...signedContract, signature_method: 'typed' } })
    expect(typed.html).toContain('subscriptions.contract.signatureMethods.typed')

    const unsigned = await render({ data: { ...signedContract, answer: null, answered_at: null, signed_by: null, signed_at: null, signature_method: null } })
    expect(unsigned.html).toContain('subscriptions.contract.answers.none')
    expect(unsigned.html).toContain('data-tone="neutral"')
    expect(unsigned.html).not.toContain('subscriptions-contract-answered-at')
    expect(unsigned.html).not.toContain('subscriptions-contract-signer')
    expect(unsigned.html).not.toContain('subscriptions-contract-signature-method')
  })

  it('hides without an error on 404 (manual subscription) and on 403', async () => {
    const missing = await render({ data: null })
    expect(missing.html).not.toContain('subscriptions-contract')
    expect(missing.html).not.toContain('contract-error')

    const notFound = await render({ data: undefined, error: new ApiError(404, 'not_found', 'no contract') })
    expect(notFound.html).not.toContain('subscriptions-contract')
    expect(notFound.html).not.toContain('contract-error')

    const forbidden = await render({ data: undefined, error: new ApiError(403, 'forbidden', 'forbidden') })
    expect(forbidden.html).not.toContain('subscriptions-contract')
    expect(forbidden.html).not.toContain('contract-error')
  })

  it('hides and disables the query without sales.read', async () => {
    const { html, useContract } = await render({ read: false })
    expect(html).not.toContain('subscriptions-contract')
    expect(Vue.toValue(useContract.mock.calls[0]![1])).toBe(false)
  })

  it('shows an error state without the PDF link on server failure', async () => {
    const { html } = await render({ data: undefined, error: new ApiError(503, 'unavailable', 'down') })
    expect(html).toContain('subscriptions-contract')
    expect(html).toContain('contract-error')
    expect(html).not.toContain('subscriptions-contract-pdf')
  })
})
