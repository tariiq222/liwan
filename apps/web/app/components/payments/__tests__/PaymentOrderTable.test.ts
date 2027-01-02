import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as paymentOrders from '../../../composables/paymentOrders'
import * as formatCurrency from '../../../utils/formatCurrency'

const order = {
  id: 7, number: 'S00007', customer: 'Sara', date: '2026-12-30T09:00:00Z', status: 'cancelled', needs_attention: false,
  currency: 'SAR', amount_total: 150, amount_due: 0, amount_received: 120, amount_to_refund: 40, expires_at: null,
}

const table = Vue.defineComponent({
  props: ['rows', 'columns', 'emptyText', 'rowTo', 'phone'],
  setup(props, { slots }) {
    // The real table draws one of the two representations, so the stub does too.
    if (props.phone) return () => props.rows.map((row: typeof order) => slots['mobile-row']!({ row }))
    return () => props.rows.length === 0
      ? Vue.h('p', props.emptyText)
      : Vue.h('div', [
          Vue.h('ul', props.columns.map((column: { id: string; header: string }) => Vue.h('li', column.header))),
          ...props.rows.map((row: typeof order) => Vue.h('div', [
            Vue.h('a', { 'data-row-to': JSON.stringify(props.rowTo(row)) }),
            ...Object.keys(slots).filter(name => name.endsWith('-cell')).map(name => slots[name]!({ row: { original: row } })),
          ])),
        ])
  },
})
const badge = Vue.defineComponent({ props: ['tone', 'label'], setup: props => () => Vue.h('span', { 'data-tone': props.tone }, props.label) })
const link = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('a', slots.default?.()) })

function render(orders: object[], phone = false) {
  return renderShared(resolve(import.meta.dirname, '../PaymentOrderTable.vue'), {
    orders, toFor: (id: number) => `/orders/${id}`, emptyText: 'nothing yet', emptyIcon: 'i-lucide-receipt-text',
  }, {}, {
    globals: { useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('en') }) },
    modules: {
      '@liwan/ui/app/composables/calendarDate': { formatLiwanDate: () => '30/12/2026' },
      '@/composables/paymentOrders': paymentOrders,
      '@/utils/formatCurrency': formatCurrency,
    },
    stubs: { SharedDataTable: Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h(table, { ...attrs, phone }, slots) }), SharedStatusBadge: badge, NuxtLink: link },
  })
}

describe('PaymentOrderTable', () => {
  it('shows each order with its number, customer, date, status and three amounts', async () => {
    const html = await render([order])
    for (const column of ['number', 'customer', 'date', 'status', 'total', 'received', 'toRefund']) {
      expect(html).toContain(`payments.onlineOrders.columns.${column}`)
    }
    for (const value of ['S00007', 'Sara', '30/12/2026', 'payments.onlineOrders.status.cancelled', '150.00 SAR', '120.00 SAR', '40.00 SAR']) {
      expect(html).toContain(value)
    }
    expect(html).toContain('/orders/7')
    expect(html).toContain('data-tone="destructive"')
  })

  it('marks only an order that needs review', async () => {
    expect(await render([order])).not.toContain('payments.onlineOrders.needsAttention')
    expect(await render([{ ...order, needs_attention: true }])).toContain('payments.onlineOrders.needsAttention')
  })

  it('writes each amount in the currency of its own order', async () => {
    const html = await render([order, { ...order, id: 8, currency: 'USD' }])
    expect(html).toContain('150.00 SAR')
    expect(html).toContain('$150.00')
  })

  it('draws a phone row that opens the order, with its number, customer, status, amounts and review mark', async () => {
    const html = await render([{ ...order, needs_attention: true }], true)
    expect(html).toMatch(/<a to="\/orders\/7"/)
    const text = html.replace(/<!--.*?-->/g, '').replace(/<[^>]+>/g, '|').replace(/\|+/g, '|')
    for (const part of [
      '|S00007|Sara|payments.onlineOrders.status.cancelled|payments.onlineOrders.needsAttention|',
      '|payments.onlineOrders.columns.date|30/12/2026|',
      '|payments.onlineOrders.columns.total|150.00 SAR|',
      '|payments.onlineOrders.columns.received|120.00 SAR|',
      '|payments.onlineOrders.columns.toRefund|40.00 SAR|',
    ]) {
      expect(text).toContain(part)
    }
    expect(await render([order], true)).not.toContain('payments.onlineOrders.needsAttention')
  })

  it('passes the empty text to the table', async () => {
    expect(await render([])).toContain('nothing yet')
  })
})
