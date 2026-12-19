import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import { InventoryPickingStateSchema, SalesDeliveredProductsDetailsSchema, SalesOpenDeliveriesDetailsSchema, SalesDeliveryStatusSchema, SalesGoodsInvoicePolicySchema, SalesDeliveryModeSchema } from '@liwan/contracts'
import * as formFeedback from '../../../utils/formFeedback'
import * as salesErrors from '../../../composables/sales/salesErrors'
import * as salesStatus from '../salesStatus'
import ar from '../../../../i18n/locales/ar/sales.json'
import en from '../../../../i18n/locales/en/sales.json'

const link = Vue.defineComponent({ inheritAttrs: false, props: ['to'], setup: (props, { attrs, slots }) => () => Vue.h('a', { href: props.to, 'data-testid': attrs['data-testid'] }, slots.default?.()) })
const badge = Vue.defineComponent({ inheritAttrs: false, props: ['label', 'tone'], setup: props => () => Vue.h('span', { 'data-badge': props.label, 'data-tone': props.tone }) })
const section = Vue.defineComponent({ inheritAttrs: false, props: ['title'], setup: (props, { slots }) => () => Vue.h('section', [Vue.h('h2', props.title), slots.actions?.(), slots.default?.()]) })
const card = Vue.defineComponent({ inheritAttrs: false, props: ['title', 'canEdit'], setup: (props, { slots }) => () => Vue.h('section', { 'data-can-edit': String(props.canEdit) }, [props.title, slots.default?.()]) })
const field = Vue.defineComponent({ props: ['label', 'error'], setup: (props, { slots }) => () => Vue.h('div', [props.label, props.error ? Vue.h('p', { 'data-error': props.error }) : null, slots.default?.()]) })
const alert = Vue.defineComponent({ inheritAttrs: false, props: ['title'], setup: (props, { attrs, slots }) => () => Vue.h('div', attrs, [Vue.h('p', props.title), slots.description?.()]) })
const confirm = Vue.defineComponent({ inheritAttrs: false, props: ['title', 'confirmLabel'], setup: props => () => Vue.h('div', { 'data-confirm': props.confirmLabel }) })
const option = Vue.defineComponent({
  props: ['options', 'disabled', 'modelValue'],
  setup: (props, { attrs }) => () => Vue.h('div', { 'data-testid': attrs['data-testid'], 'data-disabled': String(props.disabled) }, (props.options as { value: string; label: string; disabled?: boolean }[]).map(item => Vue.h('i', { 'data-option': item.value, 'data-option-disabled': String(!!item.disabled) }, item.label))),
})

const messages: Record<string, string> = {
  'sales.delivery.title': 'التسليم', 'sales.delivery.hint': 'بضائع الطلب', 'sales.delivery.open': 'إنشاء التسليم', 'sales.delivery.pickings': 'أذونات التسليم',
  'sales.delivery.noPickings': 'لا إذن بعد', 'sales.delivery.pickingsHidden': 'تظهر لمن يقرأ المخزون', 'sales.delivery.confirmAction': 'أنشئ',
  'sales.delivery.lines.ordered': 'المطلوب', 'sales.delivery.lines.delivered': 'المسلّم',
  'sales.settings.delivery.errors.openDeliveries': 'أذونات مفتوحة', 'sales.settings.delivery.errors.deliveredProductsExist': 'منتجات على المسلّم', 'sales.settings.delivery.errors.more': '{count} أخرى',
  'sales.settings.delivery.policy.needsPicking': 'تحتاج إذن تسليم', 'sales.settings.delivery.needsInventory': 'تحتاج صلاحية المخزون',
}
for (const value of SalesDeliveryStatusSchema.options) messages[`sales.delivery.status.${value}`] = `status-${value}`
for (const value of InventoryPickingStateSchema.options) messages[`sales.delivery.pickingStates.${value}`] = `picking-${value}`
for (const value of SalesDeliveryModeSchema.options) messages[`sales.settings.delivery.${value}`] = `mode-${value}`
for (const value of SalesGoodsInvoicePolicySchema.options) messages[`sales.settings.delivery.policy.${value}`] = `policy-${value}`

const pending = Vue.ref(false)
const renderPanel = (props: Record<string, unknown>) => renderShared(resolve(import.meta.dirname, '../SalesOrderDelivery.vue'), props, {}, {
  hydrated: true, messages, stubs: { NuxtLink: link, SharedStatusBadge: badge, SharedRecordSection: section, SharedInlineConfirm: confirm, UAlert: alert },
  modules: {
    '@/utils/formFeedback': formFeedback,
    '@/composables/sales/salesErrors': salesErrors,
    '@/composables/sales/useSalesDelivery': { useDeliverSalesOrder: () => ({ mutateAsync: async () => ({}), isPending: pending }) },
    './salesStatus': salesStatus,
  },
})

const lines = [
  { line_id: 12, product: { id: 1, name: 'زيت' }, ordered: 10, delivered: 4 },
  { line_id: 14, product: { id: 2, name: 'عسل' }, ordered: 1500, delivered: 0 },
]
const delivery = { status: 'partial', lines, pickings: [{ id: 31, name: 'WH/OUT/00007', state: 'assigned' }, { id: 28, name: 'WH/OUT/00005', state: 'done' }], can_deliver: false }

describe('SalesOrderDelivery', () => {
  it('shows the status, each goods line with delivered over ordered, and each delivery order linking to inventory', async () => {
    const html = await renderPanel({ delivery, orderId: 2 })
    expect(html).toContain('data-badge="status-partial"')
    expect(html).toContain('data-tone="warning"')
    expect(html).toContain('data-testid="sales-delivery-line-12"')
    expect(html).toContain('>1,500<')
    expect(html).toContain('href="/inventory/pickings/31"')
    expect(html).toContain('href="/inventory/pickings/28"')
    expect(html).toContain('data-badge="picking-assigned"')
    expect(html).toContain('data-badge="picking-done"')
  })

  it('offers the delivery only when the server says the caller may create it', async () => {
    expect(await renderPanel({ delivery, orderId: 2 })).not.toContain('sales-delivery-open')
    const ready = await renderPanel({ delivery: { ...delivery, status: 'to_create', pickings: [], can_deliver: true }, orderId: 2 })
    expect(ready).toContain('data-testid="sales-delivery-open"')
    expect(ready).toContain('data-badge="status-to_create"')
    expect(ready).toContain('data-testid="sales-delivery-pickings-empty"')
    // The question is inline and closed until the button is pressed.
    expect(ready).not.toContain('data-confirm')
  })

  it('names no delivery order to a caller who cannot read inventory', async () => {
    const html = await renderPanel({ delivery: { ...delivery, pickings: null }, orderId: 2 })
    expect(html).toContain('data-testid="sales-delivery-pickings-hidden"')
    expect(html).not.toContain('WH/OUT')
    expect(html).not.toContain('/inventory/pickings')
  })

  it('waits for hydration before the button works', async () => {
    const html = await renderShared(resolve(import.meta.dirname, '../SalesOrderDelivery.vue'), { delivery: { ...delivery, can_deliver: true }, orderId: 2 }, {}, {
      hydrated: false, messages, stubs: { NuxtLink: link, SharedStatusBadge: badge, SharedRecordSection: section, SharedInlineConfirm: confirm, UAlert: alert },
      modules: { '@/utils/formFeedback': formFeedback, '@/composables/sales/salesErrors': salesErrors, '@/composables/sales/useSalesDelivery': { useDeliverSalesOrder: () => ({ mutateAsync: async () => ({}), isPending: pending }) }, './salesStatus': salesStatus },
    })
    expect(html).toMatch(/<button[^>]*\sdisabled[^>]*data-testid="sales-delivery-open"/)
    expect(await renderPanel({ delivery: { ...delivery, can_deliver: true }, orderId: 2 })).not.toMatch(/<button[^>]*\sdisabled[^>]*data-testid="sales-delivery-open"/)
  })
})

const refusal = Vue.ref<unknown>(null)
const draft = Vue.ref<Record<string, string>>({ delivery_mode: 'none', goods_invoice_policy_default: 'ordered' })
const renderCard = (props: Record<string, unknown>, can: (capability: string) => boolean = () => true) => renderShared(resolve(import.meta.dirname, '../settings/SalesDeliveryCard.vue'), props, {}, {
  hydrated: true, messages, stubs: { SharedSettingsCard: card, UFormField: field, SharedOptionCards: option, UAlert: alert },
  globals: { useAccess: () => ({ can }) },
  modules: {
    '@liwan/contracts': { SalesDeliveredProductsDetailsSchema, SalesOpenDeliveriesDetailsSchema },
    '@/composables/sales/useSalesSettingsCard': { useSalesSettingsCard: () => ({ draft, state: Vue.ref({ saving: false, reloading: false }), save: () => {}, revert: () => {}, reload: () => {}, refusedField: Vue.ref(null), refusal }) },
  },
})
const settings = { delivery_mode: 'none', goods_invoice_policy_default: 'ordered', revision: 1, can_manage: true }

describe('SalesDeliveryCard', () => {
  it('offers both choices of each setting, and not invoicing on the delivered quantity while nothing is delivered', async () => {
    draft.value = { delivery_mode: 'none', goods_invoice_policy_default: 'ordered' }
    const html = await renderCard({ settings, canEdit: true, reloadSettings: async () => settings })
    for (const value of ['none', 'picking', 'ordered', 'delivered']) expect(html).toContain(`data-option="${value}"`)
    expect(html).toContain('data-option="delivered" data-option-disabled="true"')
    expect(html).toContain('data-option="ordered" data-option-disabled="false"')
    expect(html).toContain('data-testid="sales-delivery-mode" data-disabled="false"')
    expect(html).not.toContain('data-error')
  })

  it('offers invoicing on the delivered quantity once deliveries are made', async () => {
    draft.value = { delivery_mode: 'picking', goods_invoice_policy_default: 'delivered' }
    const html = await renderCard({ settings, canEdit: true, reloadSettings: async () => settings })
    expect(html).toContain('data-option="delivered" data-option-disabled="false"')
    expect(html).not.toContain('data-error')
  })

  it('says why a pair the server would refuse cannot be saved', async () => {
    draft.value = { delivery_mode: 'none', goods_invoice_policy_default: 'delivered' }
    expect(await renderCard({ settings, canEdit: true, reloadSettings: async () => settings })).toContain('data-error="تحتاج إذن تسليم"')
  })

  it('is read only without the sales right, and also without the inventory right, saying so', async () => {
    draft.value = { delivery_mode: 'none', goods_invoice_policy_default: 'ordered' }
    const viewOnly = await renderCard({ settings, canEdit: false, reloadSettings: async () => settings })
    expect(viewOnly).toContain('data-testid="sales-delivery-mode" data-disabled="true"')
    expect(viewOnly).not.toContain('sales-delivery-needs-inventory')
    const salesOnly = await renderCard({ settings, canEdit: true, reloadSettings: async () => settings }, capability => capability !== 'inventory.settings.manage')
    expect(salesOnly).toContain('data-testid="sales-delivery-mode" data-disabled="true"')
    expect(salesOnly).toContain('data-testid="sales-delivery-policy" data-disabled="true"')
    expect(salesOnly).toContain('data-can-edit="false"')
    expect(salesOnly).toContain('data-testid="sales-delivery-needs-inventory"')
  })

  it('lists what keeps the deliveries on after a refusal, and how many more sit where the caller reads nothing', async () => {
    draft.value = { delivery_mode: 'picking', goods_invoice_policy_default: 'ordered' }
    refusal.value = { status: 422, code: 'open_deliveries', details: { items: [{ picking: { id: 31, name: 'WH/OUT/00007' }, product: { id: 5, name: 'زيت' } }, { picking: { id: 32, name: 'WH/OUT/00008' }, product: { id: 6, name: 'سكر' } }], hidden: 3 } }
    const html = await renderCard({ settings, canEdit: true, reloadSettings: async () => settings })
    expect(html).toContain('أذونات مفتوحة')
    expect(html).toContain('WH/OUT/00007')
    expect(html).toContain('WH/OUT/00008 · سكر')
    expect(html).toContain('3 أخرى')
    refusal.value = { status: 422, code: 'delivered_products_exist', details: { count: 1 } }
    const products = await renderCard({ settings, canEdit: true, reloadSettings: async () => settings })
    expect(products).toContain('منتجات على المسلّم')
    expect(products).not.toContain('sales-delivery-blockers-hidden')
    refusal.value = { status: 422, code: 'invalid', details: {} }
    expect(await renderCard({ settings, canEdit: true, reloadSettings: async () => settings })).not.toContain('sales-delivery-blockers')
    refusal.value = null
  })
})

// Every value the server can send has a word in both languages, so a new one fails here and not as a raw key on a page.
const at = (tree: unknown, path: string) => path.split('.').reduce<unknown>((node, key) => (node as Record<string, unknown> | undefined)?.[key], tree)
const missing = (tree: unknown, locale: string, paths: string[]) => paths.filter(path => typeof at(tree, path) !== 'string' || at(tree, path) === '').map(path => `${locale}: ${path}`)

describe('the delivery strings', () => {
  it('has a word for every status, picking state, setting choice and refusal, in both languages', () => {
    const paths = [
      ...SalesDeliveryStatusSchema.options.map(value => `delivery.status.${value}`),
      ...InventoryPickingStateSchema.options.map(value => `delivery.pickingStates.${value}`),
      ...SalesDeliveryModeSchema.options.flatMap(value => [`settings.delivery.${value}`, `settings.delivery.${value}Hint`]),
      ...SalesGoodsInvoicePolicySchema.options.flatMap(value => [`settings.delivery.policy.${value}`, `settings.delivery.policy.${value}Hint`]),
      ...['title', 'hint', 'mode', 'modeHint', 'needsInventory', 'policy.title', 'policy.hint', 'policy.needsPicking'].map(value => `settings.delivery.${value}`),
      ...['openDeliveries', 'deliveredProductsExist', 'more'].map(value => `settings.delivery.errors.${value}`),
      ...['title', 'hint', 'pickings', 'noPickings', 'pickingsHidden', 'open', 'confirmTitle', 'confirmHint', 'confirmAction', 'created', 'cancelBlocked'].map(value => `delivery.${value}`),
      ...['product', 'ordered', 'delivered'].map(value => `delivery.lines.${value}`),
      ...['notConfirmed', 'off', 'locked', 'nothingToDeliver', 'forbidden'].map(value => `delivery.errors.${value}`),
      'settings.presets.import_distribution', 'settings.presets.import_distributionHint',
    ]
    expect([...missing(ar.sales, 'ar', paths), ...missing(en.sales, 'en', paths)]).toEqual([])
  })

  it('uses no em dash', () => {
    for (const tree of [ar.sales.delivery, en.sales.delivery, ar.sales.settings.delivery, en.sales.settings.delivery]) expect(JSON.stringify(tree)).not.toContain('—')
  })
})
