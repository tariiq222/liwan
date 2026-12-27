import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { overdueSubscription } from '../../../../stories/subscriptions/subscriptionsFixtures'
import { vueBindings } from '../../../../tests/vueBindings'
import { ApiError } from '../../../composables/useApi'
import * as errors from '../../../composables/subscriptions/subscriptionsErrors'
import ar from '../../../../i18n/locales/ar/subscriptions.json'
import en from '../../../../i18n/locales/en/subscriptions.json'

// The compiled component mounted on a plain object tree, with its script's imports and Nuxt's auto-imports supplied by name.
interface HostNode { props: Record<string, any>; children: HostNode[]; parent: HostNode | null; text: string }
const node = (text = ''): HostNode => ({ props: {}, children: [], parent: null, text })
const renderer = Vue.createRenderer<HostNode, HostNode>({
  patchProp: (element, key, _old, value) => { element.props[key] = value },
  insert(child, parent, anchor) {
    if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1)
    child.parent = parent
    const index = anchor ? parent.children.indexOf(anchor) : -1
    if (index < 0) parent.children.push(child)
    else parent.children.splice(index, 0, child)
  },
  remove(child) {
    if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1)
    child.parent = null
  },
  createElement: () => node(),
  createText: node,
  createComment: () => node(),
  setText: (element, text) => { element.text = text },
  setElementText: (element, text) => { element.text = text; element.children = [] },
  parentNode: element => element.parent,
  nextSibling: element => element.parent?.children[element.parent.children.indexOf(element) + 1] ?? null,
})
const textOf = (element: HostNode): string => element.text + element.children.map(textOf).join('')
const find = (element: HostNode, test: (found: HostNode) => boolean): HostNode | undefined =>
  test(element) ? element : element.children.map(child => find(child, test)).find(Boolean)

const messages = { ar, en }
const translate = (locale: 'ar' | 'en') => (key: string, params: Record<string, string> = {}) => {
  const message = key.split('.').reduce<any>((at, part) => at?.[part], messages[locale])
  return typeof message === 'string' ? message.replace(/\{(\w+)\}/g, (_, name: string) => params[name] ?? '') : key
}

function mount(props: Record<string, unknown>, run: (args: unknown) => Promise<unknown>, locale: 'ar' | 'en' = 'ar') {
  const filename = resolve(import.meta.dirname, '../SubscriptionsReasonPanel.vue')
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'reason-panel', inlineTemplate: true }).content
    .replace(/^import\s*\{([^}]*)\}\s*from\s*['"]vue['"];?\s*$/gm, (_, names: string) => `const {${names.replace(/ as /g, ': ')}} = Vue`)
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const code = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  const toast = vi.fn()
  const globals = {
    Vue, ...vueBindings, ...errors, formatDate,
    saveErrorMessage: () => 'save error', SUBSCRIPTION_REASON_MAX: 500,
    useI18n: () => ({ t: translate(locale) }),
    useToast: () => ({ add: toast }),
    useSubscriptionAction: () => ({ mutateAsync: run, isPending: Vue.ref(false) }),
  }
  const component = new Function(...Object.keys(globals), code)(...Object.values(globals))
  const state = Vue.shallowRef(props)
  const shown = Vue.ref(true)
  const root = node()
  const app = renderer.createApp({ render: () => shown.value ? Vue.h(component, state.value) : null })
  const slot = (name: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h(name, slots.default?.()) })
  app.component('UFormField', slot('field'))
  app.component('UTextarea', Vue.defineComponent({ props: ['modelValue'], emits: ['update:modelValue'], setup: (_, { emit }) => () => Vue.h('textarea', { onType: (value: string) => emit('update:modelValue', value) }) }))
  app.component('SharedDateField', slot('date'))
  app.component('SharedInlineConfirm', Vue.defineComponent({
    inheritAttrs: false,
    props: ['disabled'],
    emits: ['confirm', 'cancel'],
    setup: (confirmProps, { emit, slots }) => () => Vue.h('confirm', { disabled: confirmProps.disabled, onConfirm: () => emit('confirm') }, slots.default?.()),
  }))
  app.mount(root)
  const confirmNode = () => find(root, found => typeof found.props.onConfirm === 'function')!
  return {
    toast, state, shown,
    disabled: () => confirmNode().props.disabled as boolean,
    text: () => textOf(root).replace(/[\u2066\u2069]/g, ''),
    async type(value: string) { find(root, found => typeof found.props.onType === 'function')!.props.onType(value); await Vue.nextTick() },
    async confirm() { confirmNode().props.onConfirm(); await new Promise(done => setTimeout(done)) },
  }
}

const named = { requested_period_start: '2026-12-01', requested_period_end: '2026-12-31' }
const refused = (reason: string, period_start: string | null = null, period_end: string | null = null) => new ApiError(409, 'conflict', 'x', undefined, { reason, ...named, period_start, period_end })
const periodChanged = () => refused('period_changed', '2027-01-01', '2027-01-31')
const requested = (locale: 'ar' | 'en') => messages[locale].subscriptions.errors.requestedPeriod.replace('{start}', '01/12/2026').replace('{end}', '31/12/2026')

describe('SubscriptionsReasonPanel settling a period', () => {
  it.each(['activate', 'cover'])('%s sends the period shown when the panel opened, not one refetched behind it', async (kind) => {
    const run = vi.fn().mockResolvedValue({})
    const panel = mount({ subscription: overdueSubscription, kind }, run)
    panel.state.value = { kind, subscription: { ...overdueSubscription, settle_period: { period_start: '2026-12-01', period_end: '2027-02-28' } } }
    await panel.type('مدفوع نقدًا')
    await panel.confirm()
    expect(run).toHaveBeenCalledWith({ id: 3, action: kind, body: { reason: 'مدفوع نقدًا', period_start: '2026-12-01', period_end: '2026-12-31' } })
  })

  it.each(['ar', 'en'] as const)('%s: names the reported period and cannot be confirmed again', async (locale) => {
    const run = vi.fn().mockRejectedValue(periodChanged())
    const panel = mount({ subscription: overdueSubscription, kind: 'cover' }, run, locale)
    await panel.type('cash')
    await panel.confirm()
    const message = messages[locale].subscriptions.errors.conflict.period_changed.replace('{start}', '01/01/2027').replace('{end}', '31/01/2027')
    expect(panel.text()).toContain(`${requested(locale)} ${message}`)
    await panel.type('cash again')
    await panel.confirm()
    expect(panel.text()).toContain(message)
    expect(panel.disabled()).toBe(true)
    expect(run).toHaveBeenCalledTimes(1)
    expect(panel.toast).not.toHaveBeenCalled()
  })

  const repeats = [['cover', 'nothing_due'], ['activate', 'not_activatable']] as const

  it.each(repeats)('%s: an immediate repeat (%s) names the period the request was about, then the reason', async (kind, reason) => {
    for (const locale of ['ar', 'en'] as const) {
      const panel = mount({ subscription: overdueSubscription, kind }, vi.fn().mockRejectedValue(refused(reason)), locale)
      await panel.type('cash')
      await panel.confirm()
      expect(panel.text()).toContain(`${requested(locale)} ${messages[locale].subscriptions.errors.conflict[reason]}`)
      expect(panel.disabled()).toBe(false)
    }
  })

  it('a refusal without the settlement details says the reason alone', async () => {
    const panel = mount({ subscription: overdueSubscription, kind: 'cover' }, vi.fn().mockRejectedValue(new ApiError(409, 'conflict', 'x', undefined, { reason: 'nothing_due' })))
    await panel.type('cash')
    await panel.confirm()
    expect(panel.text()).toContain(ar.subscriptions.errors.conflict.nothing_due)
    expect(panel.text()).not.toContain('01/12/2026')
  })

  type ReloadRefusal = [kind: string, refusal: ApiError, said: string]

  it.each<ReloadRefusal>([
    ['activate', periodChanged(), ar.subscriptions.errors.conflict.period_changed.replace('{start}', '01/01/2027').replace('{end}', '31/01/2027')],
    ...repeats.map(([kind, reason]): ReloadRefusal => [kind, refused(reason), ar.subscriptions.errors.conflict[reason]]),
  ])('%s: a refusal whose reload closed the panel is said in a toast, without sending again', async (kind, refusal, said) => {
    let closePanel = () => {}
    const run = vi.fn(async () => {
      closePanel()
      await Vue.nextTick()
      throw refusal
    })
    const panel = mount({ subscription: overdueSubscription, kind }, run)
    closePanel = () => { panel.shown.value = false }
    await panel.type('cash')
    await panel.confirm()
    expect(panel.toast).toHaveBeenCalledTimes(1)
    expect(panel.toast.mock.calls[0]![0].title.replace(/[\u2066\u2069]/g, '')).toBe(`${requested('ar')} ${said}`)
    expect(run).toHaveBeenCalledTimes(1)
  })

  it.each(['ar', 'en'] as const)('%s: sends nothing for a record with no period to settle, and says only that', async (locale) => {
    const run = vi.fn()
    const panel = mount({ subscription: { ...overdueSubscription, settle_period: null }, kind: 'cover' }, run, locale)
    await panel.type('cash')
    await panel.confirm()
    expect(run).not.toHaveBeenCalled()
    expect(panel.text()).toContain(messages[locale].subscriptions.errors.noSettlePeriod)
  })
})
