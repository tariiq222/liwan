import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import type { PaymentOrderDetail } from '@liwan/contracts'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as calendarDate from '@liwan/ui/app/composables/calendarDate'
import * as paymentOrders from '../../../composables/paymentOrders'
import * as formatCurrency from '../../../utils/formatCurrency'

const ORDER: PaymentOrderDetail = {
  id: 7, number: 'S00007', customer: 'Sara', date: '2026-12-30T09:00:00Z', status: 'cancelled', needs_attention: false, currency: 'SAR',
  amount_total: 150, amount_due: 0, amount_received: 120, amount_to_refund: 40, expires_at: null,
  lines: [{ name: 'Consulting', quantity: 1.5, amount: 150 }],
  transactions: [
    { id: 1, kind: 'payment', state: 'done', amount: 150, provider: 'Paymob', reference: 'PMB-1', date: '2026-12-30T09:05:00Z' },
    { id: 2, kind: 'refund', state: 'pending', amount: 30, provider: 'Paymob', reference: '', date: null },
  ],
  partial_refunds: false,
}

const table = Vue.defineComponent({
  props: ['rows', 'columns', 'emptyText'],
  setup: (props, { slots }) => () => props.rows.length === 0
    ? Vue.h('p', props.emptyText)
    : Vue.h('div', [
        ...props.columns.map((column: { header: string }) => Vue.h('b', column.header)),
        ...props.rows.map((row: object) => Vue.h('ul', Object.keys(slots).map(name => slots[name]!({ row: { original: row } })))),
      ]),
})
const lines = Vue.defineComponent({
  props: ['lines'],
  setup: props => () => props.lines.map((line: { description: string; amount: string; cells: { label: string; value: string }[] }) => Vue.h('p', `${line.description}|${line.cells.map(cell => `${cell.label}=${cell.value}`)}|${line.amount}`)),
})
const titled = Vue.defineComponent({ props: ['title'], setup: (props, { slots }) => () => Vue.h('section', [props.title, slots.default?.()]) })
const row = Vue.defineComponent({ props: ['label', 'value'], setup: (props, { slots }) => () => Vue.h('div', [props.label, slots.default?.() ?? props.value]) })
const badge = Vue.defineComponent({ props: ['tone', 'label'], setup: props => () => Vue.h('span', { 'data-tone': props.tone }, props.label) })
const refundForm = Vue.defineComponent({ props: ['order'], setup: props => () => Vue.h('div', { 'data-refund-form': props.order.id }) })

const render = (order: PaymentOrderDetail) => renderShared(resolve(import.meta.dirname, '../PaymentOrderDetail.vue'), { order }, {}, {
  globals: { useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('en') }) },
  modules: {
    '@liwan/ui/app/composables/calendarDate': calendarDate,
    '@/components/payments/PaymentOrderRefundForm.vue': { __esModule: true, default: refundForm },
    '@/composables/paymentOrders': paymentOrders,
    '@/utils/formatCurrency': formatCurrency,
  },
  stubs: { SharedPropertiesPanel: titled, SharedRecordSection: titled, SharedPropertyRow: row, SharedInvoiceLines: lines, SharedDataTable: table, SharedStatusBadge: badge },
})

describe('PaymentOrderDetail', () => {
  it('shows the customer, the amounts and the amount to give back, and hands the order to the refund form', async () => {
    const html = await render(ORDER)
    for (const value of ['Sara', '150.00 SAR', '120.00 SAR', '40.00 SAR', 'data-refund-form="7"']) expect(html).toContain(value)
    expect(html).not.toContain('payments.onlineOrders.refund.unavailable.nothingDue')
  })

  it('says that nothing is due back instead of an amount', async () => {
    const html = await render({ ...ORDER, amount_to_refund: 0 })
    expect(html).toContain('payments.onlineOrders.refund.unavailable.nothingDue')
    expect(html).not.toContain('40.00 SAR')
  })

  it('lists what was sold with its quantity', async () => {
    expect(await render(ORDER)).toContain('Consulting|payments.onlineOrders.lines.quantity=1.5|150.00 SAR')
  })

  it('lists every money move with its kind, state, gateway and reference', async () => {
    const html = await render(ORDER)
    for (const column of ['kind', 'amount', 'state', 'date', 'provider', 'reference']) expect(html).toContain(`payments.onlineOrders.moves.${column}`)
    for (const value of ['moves.kinds.payment', 'moves.kinds.refund', 'transactionState.done', 'transactionState.pending', 'Paymob', 'PMB-1', '30.00 SAR']) expect(html).toContain(value)
    expect(html.match(/data-tone="(\w+)"/g)).toEqual(['data-tone="success"', 'data-tone="neutral"'])
  })

  it('says when no money moved', async () => {
    expect(await render({ ...ORDER, transactions: [] })).toContain('payments.onlineOrders.moves.empty')
  })

  it('shows three decimals in a three-decimal currency', async () => {
    const html = await render({ ...ORDER, currency: 'OMR', amount_total: 23.625, amount_to_refund: 10.5 })
    expect(html).toContain('23.625')
    expect(html).toContain('10.500')
  })
})
