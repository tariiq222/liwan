import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import * as contracts from '@liwan/contracts'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'

const entry = resolve(import.meta.dirname, '../TeamRequestEntry.vue')
const receipt = resolve(import.meta.dirname, '../../account/FeedbackReceipt.vue')

const messages: Record<string, string> = {
  'helpdeskRequest.entry.subject.app_trial': 'طلب تجربة',
  'helpdeskRequest.entry.subject.subscription_change': 'طلب تغيير الاشتراك',
  'helpdeskRequest.entry.subject.subscription_cancel': 'طلب إلغاء الاشتراك',
  'helpdeskRequest.entry.defaultBody': 'أرغب في تجربة هذا التطبيق.',
}

const stub = (tag: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()) })
const UTextarea = Vue.defineComponent({
  inheritAttrs: false,
  props: { modelValue: { type: String, default: '' }, disabled: Boolean },
  emits: ['update:modelValue'],
  setup: (props, { attrs, emit }) => () => Vue.h('textarea', { ...attrs, value: props.modelValue, disabled: props.disabled, onInput: (event: { target: { value: string } }) => emit('update:modelValue', event.target.value) }),
})
const UButton = Vue.defineComponent({
  inheritAttrs: false,
  props: { label: { type: String, default: '' }, disabled: Boolean, loading: Boolean },
  setup: (props, { attrs }) => () => Vue.h('button', { ...attrs, disabled: props.disabled }, props.label),
})
const SharedSegmentedControl = Vue.defineComponent({
  inheritAttrs: false,
  props: { modelValue: { type: String, default: '' }, items: { type: Array, default: () => [] } },
  emits: ['update:modelValue'],
  setup: (props, { attrs, emit }) => () => Vue.h('div', { ...attrs, 'data-value': props.modelValue, 'data-items': (props.items as { value: string }[]).map(item => item.value).join(','), onChoose: (value: string) => emit('update:modelValue', value) }),
})

type Options = {
  kinds?: string[]
  application?: string
  user?: Record<string, unknown> | null
  manages?: boolean
  configured?: boolean
  errorMessage?: string | null
  insideRouterView?: boolean
}

function mountEntry(options: Options = {}) {
  const submit = vi.fn(async () => undefined)
  const answer = Vue.ref<unknown>(null)
  const reset = vi.fn(() => { answer.value = null })
  const user = options.user === undefined ? { read_only: false, platform: { is_demo: false } } : options.user
  const matchedRouteKey = Symbol('matched-route')
  const stubs = {
    ...DEFAULT_STUBS,
    UTextarea, UButton, SharedSegmentedControl,
    SharedFormField: stub('div'),
    SharedFormSection: stub('section'),
    SharedFormActions: stub('div'),
    SharedRecordSection: stub('section'),
    SharedUnsavedChanges: Vue.defineComponent({ props: { dirty: Boolean }, setup: props => () => Vue.h('i', { 'data-dirty': String(props.dirty) }) }),
  }
  const globals = { useHydrated: () => Vue.ref(true), useMe: () => ({ me: Vue.ref(user) }) }
  const modules = {
    '@liwan/contracts': contracts,
    'vue-router': { matchedRouteKey },
    '@/composables/useHelpdeskRequest': {
      useHelpdeskRequest: () => ({
        answer, submit, reset,
        configured: Vue.ref(options.configured ?? true),
        pending: Vue.ref(false),
        errorMessage: Vue.ref(options.errorMessage ?? null),
      }),
    },
    '@/composables/useSubscription': { useCustomerCapabilities: () => ({ can: (capability: string) => capability === 'subscription.manage' && (options.manages ?? true) }) },
    '@/components/account/FeedbackReceipt.vue': { __esModule: true, default: loadShared(receipt, { stubs, globals }) },
  }
  const Component = loadShared(entry, { messages, stubs, modules, globals, routePath: '/crm/leads' })
  const app = hostRenderer.createApp(Component, { kinds: options.kinds ?? ['app_trial'], application: options.application })
  for (const [name, component] of Object.entries(stubs)) app.component(name, component)
  if (options.insideRouterView) app.provide(matchedRouteKey, Vue.ref({}))
  const host = createHostNode()
  app.mount(host)
  const byId = (id: string) => findNode(host, node => node.props['data-testid'] === id)
  const click = async (id: string) => {
    ;(byId(id)!.props.onClick as () => void)()
    await Vue.nextTick()
  }
  const type = async (value: string) => {
    ;(byId('team-request-body')!.props.onInput as (event: { target: { value: string } }) => void)({ target: { value } })
    await Vue.nextTick()
  }
  const send = async () => {
    await (byId('team-request-form')!.props.onSubmit as (event: { preventDefault: () => void }) => Promise<void>)({ preventDefault() {} })
  }
  return { host, byId, click, type, send, submit, reset, answer }
}

const subscription = ['subscription_change', 'subscription_cancel']

describe('TeamRequestEntry', () => {
  it.each([
    ['a demo', { user: { read_only: false, platform: { is_demo: true } } }],
    ['no desk to send to', { configured: false }],
    ['no session', { user: null }],
    ['a trial for a read-only account', { user: { read_only: true } }],
    ['a plan change without subscription.manage', { kinds: subscription, manages: false }],
  ] as [string, Options][])('renders nothing for %s', (_name, options) => {
    expect(mountEntry(options).byId('team-request')).toBeUndefined()
  })

  it('offers a trial to a member, as one button until pressed', async () => {
    const { byId, click } = mountEntry({ manages: false })
    expect(byId('team-request-open')).toBeTruthy()
    expect(byId('team-request-form')).toBeUndefined()
    await click('team-request-open')
    expect(byId('team-request-form')).toBeTruthy()
    expect(byId('team-request-kind')).toBeUndefined()
  })

  it('sends a trial request with a generated subject, a default body and the current page', async () => {
    const { click, send, submit } = mountEntry({ application: 'إدارة العملاء' })
    await click('team-request-open')
    await send()
    expect(submit).toHaveBeenCalledWith({ type: 'app_trial', subject: 'طلب تجربة: إدارة العملاء', body: 'أرغب في تجربة هذا التطبيق.', application: 'إدارة العملاء', page: '/crm/leads' })
  })

  it('cuts a long application name to what the desk accepts', async () => {
    const { click, send, submit } = mountEntry({ application: 'a'.repeat(80) })
    await click('team-request-open')
    await send()
    expect(submit).toHaveBeenCalledWith(expect.objectContaining({ application: 'a'.repeat(64) }))
  })

  it('requires details for a plan change and sends the chosen kind', async () => {
    const { byId, click, type, send, submit } = mountEntry({ kinds: subscription })
    await click('team-request-open')
    expect(byId('team-request-kind')!.props['data-items']).toBe('subscription_change,subscription_cancel')
    expect(byId('team-request-submit')!.props.disabled).toBe(true)
    await send()
    expect(submit).not.toHaveBeenCalled()
    ;(byId('team-request-kind')!.props.onChoose as (value: string) => void)('subscription_cancel')
    await type('  نهاية الشهر  ')
    await send()
    expect(submit).toHaveBeenCalledWith({ type: 'subscription_cancel', subject: 'طلب إلغاء الاشتراك', body: 'نهاية الشهر', application: undefined, page: '/crm/leads' })
  })

  it('shows the answer in place of the form, then returns to the button', async () => {
    const { byId, click, type, answer, reset } = mountEntry()
    await click('team-request-open')
    await type('مسودة')
    answer.value = { ticket_number: 'TCK-7', follow_up_url: 'https://support.example.com/t/7', next_step: 'سنرد قريبًا' }
    await Vue.nextTick()
    expect(byId('team-request-form')).toBeUndefined()
    expect(byId('feedback-ticket')!.text).toBe('TCK-7')
    await click('feedback-again')
    expect(reset).toHaveBeenCalledTimes(1)
    expect(byId('team-request-open')).toBeTruthy()
    await click('team-request-open')
    expect(byId('team-request-body')!.props.value).toBe('')
  })

  it('shows a failure above the form and drops the draft on cancel', async () => {
    const { byId, click, type } = mountEntry({ errorMessage: 'تعذّر الإرسال الآن.' })
    await click('team-request-open')
    expect(byId('team-request-error')).toBeTruthy()
    await type('مسودة')
    await click('team-request-cancel')
    expect(byId('team-request-form')).toBeUndefined()
    await click('team-request-open')
    expect(byId('team-request-body')!.props.value).toBe('')
  })

  it('guards a draft only inside RouterView, where a leave guard can register', async () => {
    const guarded = mountEntry({ insideRouterView: true })
    await guarded.click('team-request-open')
    await guarded.type('مسودة')
    expect(findNode(guarded.host, node => node.props['data-dirty'] === 'true')).toBeTruthy()

    const errorPage = mountEntry()
    await errorPage.click('team-request-open')
    expect(findNode(errorPage.host, node => node.props['data-dirty'] !== undefined)).toBeUndefined()
  })
})
