import { resolve } from 'node:path'
import { test } from 'vitest'
import assert from 'node:assert/strict'
import * as Vue from 'vue'
import { renderShared } from '../../../packages/ui/test/helpers/renderShared'
import * as data from '../app/components/platform-center/customers/profileData'

test('draft invoice ids identify desktop/mobile links and their accessible names while amounts remain source values', async () => {
  const rows = [224, 225].map(id => ({ id, name: null, state: 'draft', amount_total: 207.5, amount_residual: 207.5, invoice_date: null, currency: 'SAR', payment_state: 'not_paid' }))
  let calls = 0
  const query = () => ({ data: Vue.ref({ items: calls++ === 0 ? rows : [], complete: true }), error: Vue.ref(null), isPending: Vue.ref(false), refetch: async () => {} })
  const passthrough = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('section', slots.default?.()) })
  const Table = Vue.defineComponent({ props: ['rows'], setup: props => { const slots = Vue.useSlots(); return () => Vue.h('div', props.rows.flatMap((row: unknown) => [slots['name-cell']?.({ row: { original: row } }), slots['amount_total-cell']?.({ row: { original: row } }), slots['mobile-row']?.({ row })])) } })
  const html = await renderShared(resolve(import.meta.dirname, '../app/components/platform-center/customers/CustomerInvoices.vue'), { customerId: 7 }, {}, {
    globals: { useAccess: () => ({ can: (key: string) => key === 'finance.invoices.read' }), useApi: () => ({ $api: async () => {} }) },
    modules: { '@tanstack/vue-query': { useQuery: query }, '@liwan/contracts': {}, '@liwan/ui/app/composables/calendarDate': { formatLiwanDate: () => '' }, '@/utils/formatCurrency': { formatCurrency: (value: number) => String(value) }, './profileData': data },
    messages: { 'platformCenterCustomers.draftNumber': 'مسودة #{id}', 'platformCenterCustomers.documentNewTab': 'فتح {name} (يفتح في تبويب جديد)' },
    stubs: { SharedRecordSection: passthrough, SharedDataTable: Table },
  })
  for (const id of [224, 225]) {
    assert.equal((html.match(new RegExp(`aria-label="فتح مسودة #${id}`, 'g')) ?? []).length, 2)
    assert.equal((html.match(new RegExp(`>مسودة #${id}<`, 'g')) ?? []).length, 2)
  }
  assert.ok(html.includes('207.5'))
})
