import { resolve } from 'node:path'
import type { FinanceInvoice, FinancePayment } from '@liwan/contracts'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import * as VueUse from '@vueuse/core'
import { afterEach, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import * as invoicesData from '../../../../composables/finance/useFinanceInvoices'
import * as financeErrors from '../../financeErrors'
import * as invoiceErrors from '../../invoices/invoiceErrors'
import * as invoiceKinds from '../../invoices/invoiceKinds'
import * as amount from '../../invoices/formatAmount'

afterEach(() => { vi.unstubAllGlobals() })

const invoice = (id: number, over: Partial<FinanceInvoice> = {}) => ({
  id, name: `INV/${id}`, partner: { id: 20, name: 'Customer' }, currency: 'SAR', amount_residual: 0, ...over,
}) as FinanceInvoice

it('asks for the payment partner’s posted documents and reaches one beyond the first page', async () => {
  // 250 documents of this partner; the only one still owed in the payment's currency is on the second page.
  const documents = Array.from({ length: 250 }, (_, index) => invoice(index + 1))
  documents[229] = invoice(230, { amount_residual: 40 })
  documents[230] = invoice(231, { amount_residual: 10, currency: 'USD' })
  const api = vi.fn(async (_url: string, { query }: { query: { limit: number; offset: number } }) => ({
    items: documents.slice(query.offset, query.offset + query.limit), total: documents.length,
  }))
  vi.stubGlobal('useApi', () => ({ $api: api }))

  let offered: { value: number }[] = []
  const Select = Vue.defineComponent({ props: ['items'], setup: props => () => { offered = props.items as typeof offered; return null } })
  const PaymentAllocate = loadShared(resolve(import.meta.dirname, '../PaymentAllocate.vue'), {
    modules: {
      '@vueuse/core': VueUse,
      '@/composables/finance/useFinanceInvoices': invoicesData,
      '@/composables/finance/useFinancePayments': { useFinancePaymentAllocate: () => ({ isPending: Vue.ref(false), mutateAsync: vi.fn() }) },
      '../financeErrors': financeErrors, '../invoices/invoiceErrors': invoiceErrors,
      '../invoices/invoiceKinds': invoiceKinds, '../invoices/formatAmount': amount,
    },
  })
  const app = hostRenderer.createApp(PaymentAllocate, { payment: { id: 5, partner: { id: 20, name: 'Customer' }, currency: 'SAR', unallocated: 100 } as unknown as FinancePayment })
  app.use(VueQueryPlugin, { queryClient: new QueryClient({ defaultOptions: { queries: { retry: false } } }) })
  const pass = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
  app.component('UCard', pass).component('UAlert', pass).component('UButton', pass).component('USelectMenu', Select)
  app.mount(createHostNode())

  await expect.poll(() => offered.map(item => item.value)).toEqual([230])
  expect(api.mock.calls.map(([, options]) => options.query)).toEqual([
    { partner_id: 20, state: 'posted', q: undefined, limit: 200, offset: 0 },
    { partner_id: 20, state: 'posted', q: undefined, limit: 200, offset: 200 },
  ])
  app.unmount()
})
