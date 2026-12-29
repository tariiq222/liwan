import { resolve } from 'node:path'
import { test } from 'vitest'
import { SubscriptionLineSchema, SubscriptionSetLinesSchema } from '@liwan/contracts'
import { subscriptionLinesReview } from '../../../apps/web/app/composables/subscriptions/subscriptionsDraft'
import assert from 'node:assert/strict'
import * as Vue from 'vue'
import { renderShared } from '../../../packages/ui/test/helpers/renderShared'
import * as choices from '../app/components/platform-center/customers/moduleChoices'
import * as pricing from '../app/components/platform-center/customers/modulePricing'

const filename = resolve(import.meta.dirname, '../app/components/platform-center/customers/CustomerModuleLine.vue')
const passthrough = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
const Checkbox = Vue.defineComponent({
  props: ['modelValue', 'label', 'disabled'],
  setup: props => () => Vue.h('input', { type: 'checkbox', checked: props.modelValue, disabled: props.disabled, 'aria-label': props.label }),
})
const Input = Vue.defineComponent({
  props: ['modelValue', 'disabled'],
  setup: props => () => Vue.h('input', { type: 'text', value: props.modelValue, disabled: props.disabled, 'data-price-input': true }),
})

test('the compiled module line renders base pricing together with eleven editable module controls and prices', async () => {
  const modules = Array.from({ length: 11 }, (_, index) => ({ key: `app.module${index}`, parent: 'app.enabled', requires: [] }))
  const line = { id: 1, product_id: 10, product_code: 'APP', product_name: 'Application', quantity: 1, unit_price: 0, free_until: null, options: modules.map(module => module.key) }
  const application = { id: 'app', name_ar: 'تطبيق', name_en: 'Application', modules }
  const products = modules.map((module, index) => ({ id: 20 + index, code: `LIWAN-MOD-${module.key}`, type: 'service', amount_untaxed: 0, currency: { name: 'SAR' } }))
  const plans = pricing.modulePricingPlans([{ line, application }], products, 'SAR', [line])
  const options = {
    modules: { './moduleChoices': choices, './modulePricing': pricing, '@/utils/formatCurrency': { formatCurrency: (amount: number, currency: string) => `${amount} ${currency}` } },
    stubs: { SharedSubCard: passthrough, SharedStatusBadge: passthrough, UFormField: passthrough, UCheckbox: Checkbox, UInput: Input },
  }
  const props = { line, application, delivered: null, registry: [], pricing: plans.get(1), prices: new Map(), currency: 'SAR', editing: true, disabled: false }
  const html = await renderShared(filename, props, {}, options)
  assert.equal((html.match(/type="checkbox"/g) ?? []).length, 11)
  assert.equal((html.match(/data-price-input="true"/g) ?? []).length, 12)
  assert.equal((html.match(/disabled/g) ?? []).length, 0)
  // Pricing is optional: the original selection-only application still renders every module.
  const unpriced = await renderShared(filename, { ...props, pricing: undefined }, {}, options)
  assert.equal((unpriced.match(/type="checkbox"/g) ?? []).length, 11)
  assert.equal((unpriced.match(/data-price-input/g) ?? []).length, 0)
})

test('a pending signed state hides false unmapped cards and the read-only warning', async () => {
  const line = { id: 1, product_id: 10, product_code: 'APP', product_name: 'Application', quantity: 1, unit_price: 0, free_until: null, options: [], usage_used: 0, usage_limit: 0 }
  const passthroughLine = Vue.defineComponent({ setup: () => () => Vue.h('div', 'unmapped-card') })
  const options = {
    globals: { useMe: () => ({ me: Vue.ref({ id: 1, company: { id: 1 } }) }), useAccess: () => ({ can: () => true }), useApi: () => ({ $api: async () => {} }) },
    modules: {
      '@tanstack/vue-query': { useQuery: () => ({ data: Vue.ref([]), isSuccess: Vue.ref(true), isError: Vue.ref(false), isFetching: Vue.ref(false) }) },
      '@liwan/contracts': { SubscriptionLineSchema, SubscriptionSetLinesSchema },
      '~/composables/subscriptions/useSubscriptions': { useSubscriptionAction: () => ({}) },
      '~/composables/subscriptions/subscriptionsDraft': { SUBSCRIPTION_REASON_MAX: 500, subscriptionLinesReview },
      '~/utils/formFeedback': { saveErrorMessage: () => '' },
      '@/utils/formatCurrency': { formatCurrency: String },
      './CustomerModuleLine.vue': { __esModule: true, default: passthroughLine },
      './moduleChoices': choices, './modulePricing': pricing,
    },
    stubs: { SharedRecordSection: passthrough, SharedStatusBadge: passthrough, SharedUnsavedChanges: passthrough },
  }
  const props = { subscription: { id: 1, revision: 1, status: 'active', customer: { id: 7 }, currency: 'SAR', amount: 0, lines: [line], charges: [] }, state: null, pending: true }
  const component = resolve(import.meta.dirname, '../app/components/platform-center/customers/CustomerModules.vue')
  const pending = await renderShared(component, props, {}, options)
  assert.ok(pending.includes('display:none'))
  assert.ok(!pending.includes('platformCenterModules.readOnly'))
  const settled = await renderShared(component, { ...props, pending: false }, {}, options)
  assert.ok(settled.includes('platformCenterModules.readOnly'))
})
