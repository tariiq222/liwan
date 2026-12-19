import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import { PurchaseApprovalStateSchema, PurchaseBillingStatusSchema, PurchaseOrderListSchema, PurchaseOrderSchema, PurchaseOrderStateSchema, PurchaseReceiptStateSchema, PurchaseReceiptStatusSchema } from '@liwan/contracts'
import * as purchaseReceiveDraft from '../../../composables/purchase/purchaseReceiveDraft'
import * as purchaseErrors from '../../../composables/purchase/purchaseErrors'
import ar from '../../../../i18n/locales/ar/purchase.json'
import en from '../../../../i18n/locales/en/purchase.json'
import * as purchaseStatus from '../purchaseStatus'
import { PURCHASE_BILLING_TONE, PURCHASE_RECEIPT_STATE_TONE, PURCHASE_RECEIPT_TONE, PURCHASE_STATE_TONE, PURCHASE_APPROVAL_TONE } from '../purchaseStatus'

const link = Vue.defineComponent({ inheritAttrs: false, props: ['to'], setup: (props, { attrs, slots }) => () => Vue.h('a', { href: typeof props.to === 'string' ? props.to : props.to.path, 'data-testid': attrs['data-testid'] }, slots.default?.()) })
const badge = Vue.defineComponent({ inheritAttrs: false, props: ['label', 'tone'], setup: props => () => Vue.h('span', { 'data-badge': props.label, 'data-tone': props.tone }) })
const section = Vue.defineComponent({ props: ['title'], setup: (props, { slots }) => () => Vue.h('section', [Vue.h('h2', props.title), slots.default?.()]) })
const panel = Vue.defineComponent({ props: ['title'], setup: (props, { slots, attrs }) => () => Vue.h('section', { 'data-testid': attrs['data-testid'] }, [Vue.h('h3', props.title), slots.default?.()]) })
const row = Vue.defineComponent({ props: ['label', 'value'], setup: (props, { slots }) => () => Vue.h('div', [Vue.h('dt', props.label), Vue.h('dd', slots.default?.() ?? props.value)]) })
const table = Vue.defineComponent({ props: ['rows', 'rowTo'], setup: (props, { slots }) => () => Vue.h('div', (props.rows as { id: number; original?: unknown }[]).map(item => Vue.h('div', { 'data-row': item.id }, [slots['number-cell']?.({ row: { original: item } }), slots['state-cell']?.({ row: { original: item } }), slots['receipt-cell']?.({ row: { original: item } }), slots['billing-cell']?.({ row: { original: item } }), slots['total-cell']?.({ row: { original: item } })]))) })
const field = Vue.defineComponent({ props: ['label', 'error'], setup: (props, { slots }) => () => Vue.h('div', [props.label, props.error ? Vue.h('p', { 'data-error': 'true' }, props.error) : null, slots.default?.()]) })
const input = Vue.defineComponent({ inheritAttrs: false, props: ['modelValue', 'disabled'], setup: (props, { attrs }) => () => Vue.h('input', { value: props.modelValue, disabled: props.disabled, 'data-testid': attrs['data-testid'] }) })

const messages: Record<string, string> = {}
const flatten = (tree: unknown, prefix: string) => {
  for (const [key, value] of Object.entries(tree as Record<string, unknown>)) typeof value === 'string' ? messages[`${prefix}.${key}`] = value : flatten(value, `${prefix}.${key}`)
}
flatten(ar.purchase, 'purchase')
const modules = {
  '@liwan/ui/app/utils/formatDate': { formatDate: (day: string) => day.slice(0, 10) },
  '@/utils/formatCurrency': { formatCurrency: (amount: number, currency: string) => `${amount} ${currency}` },
  './purchaseStatus': purchaseStatus,
}
const file = (name: string) => resolve(import.meta.dirname, `../${name}.vue`)
const stubs = { NuxtLink: link, SharedStatusBadge: badge, SharedRecordSection: section, SharedPropertiesPanel: panel, SharedPropertyRow: row, SharedDataTable: table, UFormField: field, UInput: input }
const fixture = (name: string) => JSON.parse(readFileSync(resolve(import.meta.dirname, '../../../../../../packages/contracts/fixtures/purchase', `${name}.json`), 'utf8'))
const order = PurchaseOrderSchema.parse(fixture('order-detail'))
const pending = PurchaseOrderSchema.parse(fixture('order-detail'))
const list = PurchaseOrderListSchema.parse(fixture('order-list'))

describe('PurchaseOrderTable', () => {
  const render = (rows: unknown[]) => renderShared(file('PurchaseOrderTable'), { rows, loading: false, error: null, recordTo: (item: { id: number }) => `/purchase/${item.id}` }, {}, { hydrated: true, messages, stubs, modules })

  it('shows each order with its state, receipt and billing badges and its total', async () => {
    const html = await render(list.items.map(item => ({ ...item, original: item })))
    const item = list.items[0]!
    expect(html).toContain(item.number)
    expect(html).toContain(`data-badge="${ar.purchase.state[item.state]}"`)
    expect(html).toContain(`data-badge="${ar.purchase.receiptStatus[item.receipt_status]}"`)
    expect(html).toContain(`data-badge="${ar.purchase.billingStatus[item.billing_status]}"`)
    expect(html).toContain(`${item.amount_total} ${item.currency.name}`)
    expect(html).toContain(`href="/purchase/${item.id}"`)
  })
})

describe('PurchaseOrderLinesPanel', () => {
  const render = (value: unknown) => renderShared(file('PurchaseOrderLinesPanel'), { order: value }, {}, { hydrated: true, messages, stubs, modules })

  it('shows each line with what was received and billed, and the total without a second untaxed row when they match', async () => {
    const html = await render(order)
    expect(html).toContain(order.lines[0]!.description)
    expect(html).toContain('data-testid="purchase-record-line-0-progress"')
    expect(html).toContain('data-testid="purchase-total"')
    expect(html).not.toContain('data-testid="purchase-untaxed"')
    expect(await render({ ...order, amount_total: order.amount_untaxed + 10 })).toContain('data-testid="purchase-untaxed"')
  })

  it('says there are no lines', async () => {
    expect(await render({ ...order, lines: [] })).toContain(ar.purchase.lines.empty)
  })
})

describe('PurchaseOrderDetails', () => {
  const render = (value: unknown) => renderShared(file('PurchaseOrderDetails'), { order: value }, {}, { hydrated: true, messages, stubs, modules })

  it('shows the vendor and the receipts, and no approval panel for an order that never had one', async () => {
    const html = await render(order)
    expect(html).toContain(order.vendor.name)
    expect(html).toContain('data-testid="purchase-receipts"')
    expect(html).toContain(order.receipts[0]!.name)
    expect(html).not.toContain('data-testid="purchase-approval"')
  })

  it('shows the last decision with its comment, with no controls', async () => {
    const decided = { ...order, approval: { required: true, state: 'rejected', request_id: 9, last_decision: { decision: 'rejected', comment: 'Too high', decided_by: { id: 4, name: 'Sara', user_id: 4 }, decided_at: '2026-12-03T09:30:00Z' } } }
    const html = await render(decided)
    expect(html).toContain('data-testid="purchase-approval"')
    expect(html).toContain('data-testid="purchase-decision-comment"')
    expect(html).toContain('Too high')
    expect(html).toContain(ar.purchase.approval.decision.rejected.replace('{name}', 'Sara'))
    expect(html).not.toContain('<button')
  })

  it('leaves the receipts and note panels out when there are none', async () => {
    const html = await render({ ...order, receipts: [], note: '' })
    expect(html).not.toContain('data-testid="purchase-receipts"')
    expect(html).not.toContain('data-testid="purchase-note-text"')
  })
})

describe('PurchaseReceivePanel', () => {
  const render = (value: unknown, pending = false) => renderShared(file('PurchaseReceivePanel'), { order: value }, {}, {
    hydrated: true, messages,
    stubs: { SharedRecordSection: section, UFormField: field, UInput: input, SharedFormActions: panel },
    modules: {
      '@/utils/formFeedback': { saveErrorMessage: () => '' },
      '@/composables/purchase/purchaseErrors': purchaseErrors,
      '@/composables/purchase/purchaseReceiveDraft': purchaseReceiveDraft,
      '@/composables/purchase/usePurchaseOrders': { useReceivePurchaseOrder: () => ({ mutateAsync: async () => ({}), isPending: Vue.ref(pending) }) },
    },
  })

  it('offers a quantity for each line with something left, starting at the whole remainder', async () => {
    const html = await render(pending)
    expect(html).toContain('data-testid="purchase-receive-line-0"')
    expect(html).toContain(`value="${String(pending.lines[0]!.quantity)}"`)
    expect(html).toContain('data-testid="purchase-receive-submit"')
  })

  it('says nothing is left and turns the button off when every line is received', async () => {
    const html = await render({ ...pending, lines: pending.lines.map(line => ({ ...line, received_quantity: line.quantity })) })
    expect(html).toContain(ar.purchase.receive.nothingLeft)
    expect(html).not.toContain('data-testid="purchase-receive-line-0"')
    expect(html).toMatch(/data-testid="purchase-receive-submit"[^>]*disabled|disabled[^>]*data-testid="purchase-receive-submit"/)
  })
})

describe('the status tones', () => {
  it('give every value the server can send a tone', () => {
    expect(Object.keys(PURCHASE_STATE_TONE).sort()).toEqual([...PurchaseOrderStateSchema.options].sort())
    expect(Object.keys(PURCHASE_RECEIPT_TONE).sort()).toEqual([...PurchaseReceiptStatusSchema.options].sort())
    expect(Object.keys(PURCHASE_BILLING_TONE).sort()).toEqual([...PurchaseBillingStatusSchema.options].sort())
    expect(Object.keys(PURCHASE_RECEIPT_STATE_TONE).sort()).toEqual([...PurchaseReceiptStateSchema.options].sort())
    expect(Object.keys(PURCHASE_APPROVAL_TONE).sort()).toEqual([...PurchaseApprovalStateSchema.options].sort())
  })
})

// Every value the server can send has a word in both languages, so a new one fails here and not as a raw key on a page.
const at = (tree: unknown, path: string) => path.split('.').reduce<unknown>((node, key) => (node as Record<string, unknown> | undefined)?.[key], tree)
const missing = (tree: unknown, locale: string, paths: string[]) => paths.filter(path => typeof at(tree, path) !== 'string' || at(tree, path) === '').map(path => `${locale}: ${path}`)

describe('the purchase strings', () => {
  it('has a word for every status and state in both languages', () => {
    const paths = [
      ...PurchaseOrderStateSchema.options.map(value => `state.${value}`),
      ...PurchaseReceiptStatusSchema.options.map(value => `receiptStatus.${value}`),
      ...PurchaseBillingStatusSchema.options.map(value => `billingStatus.${value}`),
      ...PurchaseReceiptStateSchema.options.map(value => `receiptState.${value}`),
      ...PurchaseApprovalStateSchema.options.map(value => `approval.state.${value}`),
      'approval.decision.approved', 'approval.decision.rejected',
    ]
    expect([...missing(ar.purchase, 'ar', paths), ...missing(en.purchase, 'en', paths)]).toEqual([])
  })

  it('has the same keys in both languages and no em dash', () => {
    const keys = (tree: unknown, prefix = ''): string[] => Object.entries(tree as Record<string, unknown>).flatMap(([key, value]) => typeof value === 'string' ? [`${prefix}${key}`] : keys(value, `${prefix}${key}.`))
    expect(keys(ar.purchase).sort()).toEqual(keys(en.purchase).sort())
    expect(JSON.stringify(ar) + JSON.stringify(en)).not.toContain('—')
  })
})
