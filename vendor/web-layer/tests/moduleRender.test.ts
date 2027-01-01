import { resolve } from 'node:path'
import { test } from 'vitest'
import { PlatformFeatureListSchema, ProductPickListSchema, SUBSCRIPTION_LIMITS, SubscriptionLineSchema, SubscriptionSchema, SubscriptionSetLinesSchema } from '@liwan/contracts'
import { subscriptionLinesReview } from '../../../apps/web/app/composables/subscriptions/subscriptionsDraft'
import assert from 'node:assert/strict'
import * as Vue from 'vue'
import { createHostNode, findNodes, hostRenderer, type HostNode } from '../../../packages/ui/test/helpers/hostRenderer'
import { loadShared, renderShared } from '../../../packages/ui/test/helpers/renderShared'
import * as choices from '../app/components/platform-center/customers/moduleChoices'
import * as limits from '../app/components/platform-center/customers/moduleLimits'
import * as pricing from '../app/components/platform-center/customers/modulePricing'
import { PLATFORM_DELIVERY_REFUSALS, PLATFORM_SUBSCRIPTION_HOLDS, type PlatformSubscriptionState } from '@liwan/commercial-contracts/platform/read'
import ar from '../i18n/locales/ar/platformCenterModules.json'
import en from '../i18n/locales/en/platformCenterModules.json'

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
  const application = { id: 'app', name_ar: 'تطبيق', name_en: 'Application', modules, limits: [] }
  const products = modules.map((module, index) => ({ id: 20 + index, code: `LIWAN-MOD-${module.key}`, type: 'service', amount_untaxed: 0, currency: { name: 'SAR' } }))
  const plans = pricing.modulePricingPlans([{ line, application }], products, 'SAR', [line])
  const options = {
    modules: { './moduleChoices': choices, './moduleLimits': limits, './modulePricing': pricing, './CustomerModuleLimits.vue': { __esModule: true, default: passthrough }, '@/utils/formatCurrency': { formatCurrency: (amount: number, currency: string) => `${amount} ${currency}` } },
    stubs: { SharedSubCard: passthrough, SharedStatusBadge: passthrough, UFormField: passthrough, UCheckbox: Checkbox, UInput: Input },
  }
  const props = { line, application, delivered: null, registry: [], pricing: plans.get(1), prices: new Map(), currency: 'SAR', editing: true, disabled: false, limitsAmbiguous: false }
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
      './moduleChoices': choices, './moduleLimits': limits, './modulePricing': pricing,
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

// The whole card in Arabic, mounted on the object tree so its edit, confirm and save steps run for real.
const card = resolve(import.meta.dirname, '../app/components/platform-center/customers/CustomerModules.vue')
const limitsFile = resolve(import.meta.dirname, '../app/components/platform-center/customers/CustomerModuleLimits.vue')
const flatten = (value: object, prefix: string): [string, string][] => Object.entries(value).flatMap(([key, entry]) => typeof entry === 'string' ? [[`${prefix}.${key}`, entry] as [string, string]] : flatten(entry, `${prefix}.${key}`))
const messages = Object.fromEntries(flatten(ar.platformCenterModules, 'platformCenterModules'))
const say = (key: keyof typeof ar.platformCenterModules | `limits.${keyof typeof ar.platformCenterModules.limits}` | 'hold.title' | `hold.reasons.${keyof typeof ar.platformCenterModules.hold.reasons}` | `hold.refusals.${keyof typeof ar.platformCenterModules.hold.refusals}`) => messages[`platformCenterModules.${key}`]!
// `v-show` writes to `style`, which the object tree does not have.
Object.getPrototypeOf(createHostNode()).style = {}
const FormField = Vue.defineComponent({
  props: ['label', 'help', 'error', 'name'],
  setup: (props, { slots }) => () => Vue.h('label', [props.label, slots.default?.(), Vue.h('small', props.error ?? props.help)]),
})
const TextInput = Vue.defineComponent({
  props: ['modelValue', 'disabled'], emits: ['update:modelValue'],
  setup: (props, { emit }) => () => Vue.h('input', { value: props.modelValue, disabled: props.disabled, onInput: (value: string) => emit('update:modelValue', value) }),
})
const CheckInput = Vue.defineComponent({
  props: ['modelValue', 'label', 'disabled'], emits: ['update:modelValue'],
  setup: (props, { emit }) => () => Vue.h('input', { type: 'checkbox', checked: props.modelValue, disabled: props.disabled, 'aria-label': props.label, onChange: (value: boolean) => emit('update:modelValue', value) }),
})
const Confirm = Vue.defineComponent({
  props: ['description', 'confirmLabel', 'disabled'], emits: ['confirm'],
  setup: (props, { emit, slots }) => () => Vue.h('div', { role: 'alert' }, [props.description, slots.default?.(), Vue.h('button', { label: 'confirm', disabled: props.disabled, onClick: () => emit('confirm') })]),
})
const WARNING = 'تتوقف القناة في الاتجاهين.'
const module = (key: string) => ({ key, parent: 'inbox.enabled', requires: [] })
const feature = (patch: Record<string, unknown>) => ({ type: 'boolean', owner: 'addon', parent: null, requires: [], label_ar: null, label_en: null, off_warning_ar: null, off_warning_en: null, presets: [], ...patch })
const REGISTRY = PlatformFeatureListSchema.parse({ total: 3, items: [
  feature({ key: 'inbox.whatsapp', parent: 'inbox.enabled', label_ar: 'واتساب', label_en: 'WhatsApp', off_warning_ar: WARNING, off_warning_en: 'The channel stops.' }),
  feature({ key: 'inbox.team', parent: 'inbox.enabled', label_ar: 'الفريق', label_en: 'Team' }),
  feature({ key: 'inbox.channels', type: 'limit', label_ar: 'عدد القنوات', label_en: 'Channels' }),
] }).items
const APPLICATION = { id: 'inbox', name_ar: 'رسائل العملاء', name_en: 'Messages', modules: [module('inbox.whatsapp'), module('inbox.team')], limits: ['inbox.channels', 'inbox.messages_out'] }
type Line = { id: number; product_id: number; product_code: string; product_name: string; quantity: number; unit_price: number; free_until: null; usage_used: number; usage_limit: number; options?: string[]; limits?: Record<string, number> }
const LINE: Line = { id: 1, product_id: 10, product_code: 'APP', product_name: 'Application', quantity: 1, unit_price: 5, free_until: null, usage_used: 0, usage_limit: 0, options: ['inbox.team', 'inbox.whatsapp'], limits: { 'inbox.channels': 3 } }

type RegistryStatus = 'pending' | 'error' | 'success'
function mountCard({ lines = [LINE], application = APPLICATION, registry = REGISTRY, grants = ['subscriptions.manage', 'settings.company.read'], registryStatus = 'success', hold = null }: { lines?: Line[]; application?: typeof APPLICATION; registry?: typeof REGISTRY; grants?: string[]; registryStatus?: RegistryStatus; hold?: PlatformSubscriptionState['hold'] } = {}) {
  const subscription = { id: 1, revision: 4, status: 'active', customer: { id: 7 }, currency: 'SAR', amount: 5, lines, charges: [] }
  const state = {
    subscription_id: 1, revision: 4, hold, source: 'billing_source', mapping_available: true,
    applied: { features: { 'inbox.channels': 2, 'inbox.messages_out': null } },
    product_lines: lines.map(line => ({ product_code: line.product_code, quantity: line.quantity, kind: 'app', application: application.id })), module_catalog: { applications: [application] },
  }
  const sent: { id: number; action: string; body: { lines: Record<string, unknown>[]; reason: string; expected_revision: number } }[] = []
  const granted = Vue.ref(grants)
  const registryRead = Vue.ref<RegistryStatus>(registryStatus)
  let registryRetries = 0
  const options = {
    messages,
    globals: { useMe: () => ({ me: Vue.ref({ id: 1, company: { id: 1 } }) }), useAccess: () => ({ can: (key: string) => granted.value.includes(key) }), useApi: () => ({ $api: async () => subscription }) },
    modules: {
      '@tanstack/vue-query': { useQuery: ({ queryKey, enabled }: { queryKey: Vue.Ref<unknown[]>; enabled: Vue.Ref<boolean> }) => {
        if (queryKey.value[1] !== 'module-features') return { data: Vue.ref([]), isSuccess: Vue.ref(true), isError: Vue.ref(false), isFetching: Vue.ref(false) }
        const is = (status: RegistryStatus) => Vue.computed(() => (enabled.value ? registryRead.value : 'pending') === status)
        return { data: Vue.computed(() => is('success').value ? { items: registry } : undefined), isSuccess: is('success'), isError: is('error'), isFetching: Vue.computed(() => enabled.value && registryRead.value === 'pending'), refetch: () => { registryRetries++ } }
      } },
      '@liwan/contracts': { PlatformFeatureListSchema, ProductPickListSchema, SUBSCRIPTION_LIMITS, SubscriptionLineSchema, SubscriptionSchema, SubscriptionSetLinesSchema },
      '~/composables/subscriptions/useSubscriptions': { useSubscriptionAction: () => ({ mutateAsync: async (value: typeof sent[number]) => { sent.push(value); return subscription } }) },
      '~/composables/subscriptions/subscriptionsDraft': { SUBSCRIPTION_REASON_MAX: 500, subscriptionLinesReview },
      '~/utils/formFeedback': { saveErrorMessage: (error: unknown) => String(error) },
      '@/utils/formatCurrency': { formatCurrency: String },
      './moduleChoices': choices, './moduleLimits': limits, './modulePricing': pricing,
    } as Record<string, unknown>,
  }
  options.modules['./CustomerModuleLimits.vue'] = { __esModule: true, default: loadShared(limitsFile, options) }
  options.modules['./CustomerModuleLine.vue'] = { __esModule: true, default: loadShared(filename, options) }
  const component = loadShared(card, options)
  const app = hostRenderer.createApp({ render: () => Vue.h('div', { dir: 'rtl' }, [Vue.h(component, { subscription, state })]) })
  app.config.warnHandler = () => undefined
  const Button = Vue.defineComponent({ props: ['label', 'disabled', 'loading'], setup: props => () => Vue.h('button', { label: props.label, disabled: props.disabled }) })
  for (const tag of ['SharedRecordSection', 'SharedStatusBadge', 'SharedUnsavedChanges', 'SharedSubCard', 'SharedFormActions', 'SharedEmptyState', 'UAlert']) app.component(tag, tag === 'UAlert' ? Vue.defineComponent({ props: ['title', 'description'], setup: (props, { slots }) => () => Vue.h('div', [`${props.title} ${props.description ?? ''}`, slots.actions?.()]) }) : passthrough)
  for (const [tag, stub] of Object.entries({ UFormField: FormField, UInput: TextInput, UTextarea: TextInput, UCheckbox: CheckInput, UButton: Button, SharedInlineConfirm: Confirm })) app.component(tag, stub)
  const root = createHostNode()
  app.mount(root)
  const text = (node: HostNode): string => (node.type === 'comment' ? '' : node.text ?? '') + node.children.map(text).join(' ')
  const all = (predicate: (node: HostNode) => boolean) => findNodes(root, predicate)
  const button = (label: string) => all(node => node.type === 'button' && node.props.label === label)[0]
  const act = async (node: HostNode | undefined, event: string, value?: unknown) => {
    assert.ok(node, `no node for ${event}`)
    ;(node.props[event] as (value?: unknown) => void)(value)
    for (let turn = 0; turn < 10; turn++) await Vue.nextTick()
  }
  return {
    sent, granted, button, registryRead,
    registryRetries: () => registryRetries,
    text: () => text(root),
    limitInputs: () => all(node => node.type === 'input' && node.props.inputmode === 'numeric'),
    alert: () => all(node => node.props.role === 'alert')[0],
    textOf: text,
    edit: () => act(button(say('edit')), 'onClick'),
    save: () => act(button(say('save')), 'onClick'),
    confirm: () => act(button('confirm'), 'onClick'),
    type: (index: number, value: string) => act(all(node => node.type === 'input' && node.props.inputmode === 'numeric')[index], 'onInput', value),
    toggle: (label: string, checked: boolean) => act(all(node => node.props['aria-label'] === label)[0], 'onChange', checked),
    reason: (value: string) => act(all(node => node.type === 'input' && node.props.rows === 2)[0], 'onInput', value),
    retryRegistry: () => act(button(say('retryRegistry')), 'onClick'),
    unmount: () => app.unmount(),
  }
}

test('the limits block shows one left-to-right field per limit, its label or key, and the number running now', async () => {
  const view = mountCard()
  assert.equal(view.limitInputs().length, 0)
  assert.ok(view.text().includes(say('limits.title')))
  assert.ok(view.text().includes('عدد القنوات') && view.text().includes('حد inbox.messages_out'))
  assert.ok(view.text().includes(say('limits.default')))
  await view.edit()
  assert.deepEqual(view.limitInputs().map(node => [node.props.value, node.props.dir, node.props.placeholder]), [['3', 'ltr', say('limits.default')], ['', 'ltr', say('limits.default')]])
  assert.ok(view.text().includes('المطبّق الآن: 2') && view.text().includes(`المطبّق الآن: ${say('limits.unlimited')}`))
})

test('limits stay text without permission and fields close when the permission is revoked', async () => {
  const denied = mountCard({ grants: ['settings.company.read'] })
  assert.equal(denied.button(say('edit'))?.props.disabled, true)
  await denied.edit()
  assert.equal(denied.limitInputs().length, 0)
  const view = mountCard()
  await view.edit()
  assert.equal(view.limitInputs().length, 2)
  view.granted.value = ['settings.company.read']
  for (let turn = 0; turn < 3; turn++) await Vue.nextTick()
  assert.equal(view.limitInputs().length, 0)
})

test('two lines of one application show their limits as text with a note', async () => {
  const view = mountCard({ lines: [LINE, { ...LINE, id: 2, product_id: 11, product_code: 'APP2' }] })
  await view.edit()
  assert.equal(view.limitInputs().length, 0)
  assert.equal(view.text().split(say('limits.ambiguous')).length - 1, 2)
})

test('an edited limit is saved with the full map, the reason and the review, and lowering it asks nothing', async () => {
  const view = mountCard({ lines: [{ ...LINE, limits: { 'inbox.channels': 3, 'inbox.gone': 4 } }] })
  await view.edit()
  assert.equal(view.limitInputs().length, 3)
  await view.type(0, '1')
  assert.equal(view.button(say('save'))?.props.disabled, true)
  await view.reason('اتفاق مع العميل')
  await view.save()
  assert.equal(view.alert(), undefined)
  assert.equal(view.sent.length, 1)
  const body = view.sent[0]!.body
  assert.deepEqual(SubscriptionSetLinesSchema.parse(body), body)
  assert.deepEqual([body.reason, body.expected_revision], ['اتفاق مع العميل', 4])
  assert.deepEqual(body.lines, [{ product_id: 10, quantity: 1, unit_price: 5, free_until: null, options: ['inbox.team', 'inbox.whatsapp'], limits: { 'inbox.channels': 1, 'inbox.gone': 4 } }])
  assert.equal(view.limitInputs().length, 0)
})

test('clearing the last override sends an empty map and typing the stored number back is no change', async () => {
  const view = mountCard()
  await view.edit()
  await view.reason('سبب')
  await view.type(0, '')
  assert.equal(view.button(say('save'))?.props.disabled, false)
  await view.type(0, '3')
  assert.equal(view.button(say('save'))?.props.disabled, true)
  await view.type(0, '')
  await view.save()
  assert.deepEqual(view.sent[0]?.body.lines[0]?.limits, {})
})

test('an invalid number shows its error, keeps Save disabled and sends nothing', async () => {
  const view = mountCard()
  await view.edit()
  await view.reason('سبب')
  for (const text of ['١٠', '1.5', '-1', '1e3', '1000000001']) {
    await view.type(0, text)
    assert.equal(view.limitInputs()[0]?.props.value, text)
    assert.ok(view.text().includes('أدخل عددًا صحيحًا من 0 إلى 1,000,000,000'), text)
    assert.equal(view.button(say('save'))?.props.disabled, true, text)
    await view.save()
  }
  assert.equal(view.sent.length, 0)
  assert.ok(!view.text().includes(say('invalidPrice')))
})

test('an application with limits and no modules is editable, and one with neither is not', async () => {
  const limited = mountCard({ application: { ...APPLICATION, modules: [] }, lines: [{ ...LINE, options: undefined }] })
  assert.ok(!limited.text().includes(messages['platformCenterModules.blocked.modules']!))
  await limited.edit()
  assert.equal(limited.limitInputs().length, 2)
  const empty = mountCard({ application: { ...APPLICATION, modules: [], limits: [] }, lines: [{ ...LINE, options: undefined, limits: undefined }] })
  assert.ok(empty.text().includes(messages['platformCenterModules.blocked.modules']!))
  assert.ok(!empty.text().includes(say('limits.title')))
})

test('removing a module names its Arabic warning in the confirmation and keeps the stored limit', async () => {
  const view = mountCard()
  await view.edit()
  await view.toggle('واتساب', false)
  await view.toggle('الفريق', false)
  await view.reason('سبب')
  assert.equal(view.limitInputs().length, 2)
  await view.save()
  assert.equal(view.sent.length, 0)
  const items = findNodes(view.alert()!, node => node.type === 'li').map(node => view.textOf(node).replace(/\s+/g, ' ').trim())
  assert.deepEqual(items, ['الفريق', `واتساب ${WARNING}`])
  assert.ok(view.textOf(view.alert()!).includes(say('confirmHint')))
  await view.confirm()
  assert.deepEqual(view.sent[0]?.body.lines[0]?.options, [])
  assert.equal(Object.hasOwn(view.sent[0]!.body.lines[0]!, 'limits'), false)
})

test('managing subscriptions alone reads the registry, so removing a module shows its warning', async () => {
  const view = mountCard({ grants: ['subscriptions.manage'] })
  assert.ok(!view.text().includes(say('registryUnavailable')))
  await view.edit()
  await view.toggle('واتساب', false)
  await view.reason('سبب')
  await view.save()
  const items = findNodes(view.alert()!, node => node.type === 'li').map(node => view.textOf(node).replace(/\s+/g, ' ').trim())
  assert.deepEqual(items, [`واتساب ${WARNING}`])
})

test('a module removal waits for the registry and then shows its warning', async () => {
  for (const registryStatus of ['pending', 'error'] as const) {
    const view = mountCard({ registryStatus })
    await view.edit()
    assert.ok(!view.text().includes(say('removalBlocked')), registryStatus)
    await view.toggle('وحدة inbox.whatsapp', false)
    await view.reason('سبب')
    assert.ok(view.text().includes(say('removalBlocked')), registryStatus)
    assert.equal(view.button(say('save'))?.props.disabled, true, registryStatus)
    await view.retryRegistry()
    assert.equal(view.registryRetries(), 1, registryStatus)
    view.registryRead.value = 'success'
    await Vue.nextTick()
    assert.ok(!view.text().includes(say('removalBlocked')), registryStatus)
    await view.save()
    assert.ok(view.textOf(view.alert()!).includes(WARNING), registryStatus)
    // The registry is lost while the confirmation is open: there is nothing left to confirm.
    view.registryRead.value = 'error'
    await Vue.nextTick()
    assert.equal(Boolean(view.alert()), false, registryStatus)
    assert.equal(view.button(say('save'))?.props.disabled, true, registryStatus)
    assert.equal(view.sent.length, 0, registryStatus)
  }
})

test('a limit is saved without the registry because nothing is removed', async () => {
  const view = mountCard({ registryStatus: 'error' })
  await view.edit()
  await view.type(0, '5')
  await view.reason('سبب')
  await view.save()
  assert.equal(view.sent.length, 1)
})

test('a held delivery shows its reason in the card and a delivered one shows nothing', () => {
  assert.ok(!mountCard().text().includes(say('hold.title')))
  for (const reason of PLATFORM_SUBSCRIPTION_HOLDS) {
    const text = mountCard({ hold: { reason, refusal: null, held_since: '2026-12-30T12:00:00Z' } }).text()
    assert.ok(text.includes(say('hold.title')), reason)
    assert.ok(text.includes(say(`hold.reasons.${reason}`)), reason)
  }
})

test('a delivery the workspace refused for a reason the team settles says that one instead of the general reason', () => {
  for (const refusal of PLATFORM_DELIVERY_REFUSALS) {
    const text = mountCard({ hold: { reason: 'delivery_failed', refusal, held_since: '2026-12-30T12:00:00Z' } }).text()
    assert.ok(text.includes(say(`hold.refusals.${refusal}`)), refusal)
    assert.ok(!text.includes(say('hold.reasons.delivery_failed')), refusal)
  }
})

test('every hold and refusal of the platform contract is worded in both languages and no other one is', () => {
  for (const locale of [ar, en]) {
    assert.deepEqual(Object.keys(locale.platformCenterModules.hold.reasons).sort(), [...PLATFORM_SUBSCRIPTION_HOLDS].sort())
    assert.deepEqual(Object.keys(locale.platformCenterModules.hold.refusals).sort(), [...PLATFORM_DELIVERY_REFUSALS].sort())
  }
})
