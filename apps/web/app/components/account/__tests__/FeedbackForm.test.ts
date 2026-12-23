import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import * as contracts from '@liwan/contracts'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'

const form = resolve(import.meta.dirname, '../FeedbackForm.vue')
const receipt = resolve(import.meta.dirname, '../FeedbackReceipt.vue')

const messages: Record<string, string> = {
  'account.feedback.type': 'النوع',
  'account.feedback.types.feedback': 'ملاحظة',
  'account.feedback.types.issue': 'مشكلة',
  'account.feedback.subject': 'العنوان',
  'account.feedback.subjectRequired': 'اكتب عنوانًا للطلب.',
  'account.feedback.subjectInvalid': 'العنوان لا يقبل هذه الحروف.',
  'account.feedback.body': 'التفاصيل',
  'account.feedback.bodyRequired': 'اكتب تفاصيل الطلب.',
  'account.feedback.bodyInvalid': 'التفاصيل لا تقبل هذه الحروف.',
  'account.feedback.counter': '{used} / {max}',
  'account.feedback.submit': 'إرسال',
  'account.feedback.sentTitle': 'وصلنا طلبك',
  'account.feedback.ticketNumber': 'رقم الطلب',
  'account.feedback.followUp': 'متابعة الطلب',
  'account.feedback.nextStep': 'ماذا بعد؟',
  'account.feedback.sendAnother': 'إرسال طلب آخر',
}

const stub = (tag: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()) })
const UInput = Vue.defineComponent({
  inheritAttrs: false,
  props: { modelValue: { type: String, default: '' }, disabled: Boolean },
  emits: ['update:modelValue'],
  setup: (props, { attrs, emit }) => () => Vue.h('input', { ...attrs, value: props.modelValue, disabled: props.disabled, onInput: (event: { target: { value: string } }) => emit('update:modelValue', event.target.value) }),
})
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
const SharedFormField = Vue.defineComponent({
  inheritAttrs: false,
  props: { error: { type: [String, Boolean], default: undefined }, name: { type: String, default: '' } },
  setup: (props, { slots }) => () => Vue.h('div', { 'data-field': props.name }, [slots.default?.(), props.error ? Vue.h('p', { 'data-slot': 'error' }, String(props.error)) : null]),
})
const SharedSegmentedControl = Vue.defineComponent({
  inheritAttrs: false,
  props: { modelValue: { type: String, default: '' }, items: { type: Array, default: () => [] } },
  emits: ['update:modelValue'],
  setup: (props, { attrs, emit }) => () => Vue.h('div', { ...attrs, 'data-value': props.modelValue, 'data-items': (props.items as { value: string }[]).map(item => item.value).join(',') }),
})

function mountForm(options: { hydrated?: boolean; answer?: unknown; errorMessage?: string | null } = {}) {
  const hydrated = options.hydrated ?? true
  const submit = vi.fn(async () => undefined)
  const reset = vi.fn()
  const answer = Vue.ref<unknown>(options.answer ?? null)
  const unsaved = vi.fn()
  const stubs = {
    ...DEFAULT_STUBS,
    UInput, UTextarea, UButton, SharedFormField, SharedSegmentedControl,
    SharedFormSection: stub('section'),
    SharedFormActions: stub('div'),
    SharedRecordSection: stub('section'),
    SharedUnsavedChanges: Vue.defineComponent({ props: { dirty: Boolean }, setup: (props) => () => { unsaved(props.dirty); return Vue.h('i', { 'data-dirty': String(props.dirty) }) } }),
  }
  const modules = {
    '@liwan/contracts': contracts,
    '@/composables/useHelpdeskRequest': {
      useHelpdeskRequest: () => ({
        answer, submit, reset,
        pending: Vue.ref(false),
        errorMessage: Vue.ref(options.errorMessage ?? null),
      }),
    },
    '@/components/account/FeedbackReceipt.vue': { __esModule: true, default: loadShared(receipt, { messages, stubs, globals: { useHydrated: () => Vue.ref(hydrated) } }) },
  }
  const Component = loadShared(form, { messages, stubs, modules, globals: { useHydrated: () => Vue.ref(hydrated) } })
  const app = hostRenderer.createApp(Component)
  for (const [name, component] of Object.entries(stubs)) app.component(name, component)
  const host = createHostNode()
  app.mount(host)
  const byId = (id: string) => findNode(host, node => node.props['data-testid'] === id)
  const type = async (id: string, value: string) => {
    ;(byId(id)!.props.onInput as (event: { target: { value: string } }) => void)({ target: { value } })
    await Vue.nextTick()
  }
  return { host, byId, type, submit, reset, answer }
}

describe('FeedbackForm', () => {
  it('offers only feedback and problem, starting with feedback', () => {
    const { byId } = mountForm()
    expect(byId('feedback-type')!.props['data-items']).toBe('feedback,issue')
    expect(byId('feedback-type')!.props['data-value']).toBe('feedback')
  })

  it('keeps send disabled until both fields are valid and the page is hydrated', async () => {
    const { byId, type } = mountForm()
    expect(byId('feedback-submit')!.props.disabled).toBe(true)
    await type('feedback-subject', 'الحفظ لا يعمل')
    expect(byId('feedback-submit')!.props.disabled).toBe(true)
    await type('feedback-body', '   ')
    expect(byId('feedback-submit')!.props.disabled).toBe(true)
    await type('feedback-body', 'تفاصيل المشكلة')
    expect(byId('feedback-submit')!.props.disabled).toBe(false)

    const waiting = mountForm({ hydrated: false })
    expect(waiting.byId('feedback-subject')!.props.disabled).toBe(true)
    await waiting.type('feedback-subject', 'عنوان')
    await waiting.type('feedback-body', 'تفاصيل')
    expect(waiting.byId('feedback-submit')!.props.disabled).toBe(true)
  })

  it('counts code points and refuses control characters like the server does', async () => {
    const { byId, type } = mountForm()
    await type('feedback-subject', 'a😀b')
    expect(byId('feedback-subject-counter')!.text).toContain('3 / 200')
    expect(byId('feedback-body-counter')!.text).toContain('0 / 5000')
    await type('feedback-body', 'bad\u0007text')
    expect(byId('feedback-submit')!.props.disabled).toBe(true)
  })

  it('sends the chosen kind with trimmed text and nothing else', async () => {
    const { type, submit, host } = mountForm()
    await type('feedback-subject', '  عنوان  ')
    await type('feedback-body', '  تفاصيل  ')
    await (findNode(host, node => node.props.novalidate !== undefined)!.props.onSubmit as (event: { preventDefault: () => void }) => Promise<void>)({ preventDefault() {} })
    expect(submit).toHaveBeenCalledWith({ type: 'feedback', subject: 'عنوان', body: 'تفاصيل' })
  })

  it('guards the typed draft and shows a failure above the form', async () => {
    const { host, type } = mountForm({ errorMessage: 'تعذّر الإرسال الآن.' })
    expect(findNode(host, node => node.props['data-dirty'] === 'false')).toBeTruthy()
    await type('feedback-subject', 'عنوان')
    expect(findNode(host, node => node.props['data-dirty'] === 'true')).toBeTruthy()
    expect(findNode(host, node => node.props['data-testid'] === 'feedback-error')).toBeTruthy()
  })

  it('replaces the form with the answer as plain text, and starts a new request on demand', async () => {
    const answer = { ticket_number: 'TCK-7', follow_up_url: 'https://support.example.com/t/7', next_step: '<b>سنرد</b> قريبًا' }
    const { host, byId, reset } = mountForm({ answer })
    expect(findNode(host, node => node.props['data-testid'] === 'feedback-form')).toBeUndefined()
    expect(byId('feedback-ticket')!.text).toBe('TCK-7')
    expect(byId('feedback-next-step')!.text).toBe('<b>سنرد</b> قريبًا')
    const link = byId('feedback-follow-up')!
    expect(link.props.to).toBe('https://support.example.com/t/7')
    expect(link.props.rel).toBe('noopener')
    ;(byId('feedback-again')!.props.onClick as () => void)()
    expect(reset).toHaveBeenCalledTimes(1)
  })
})
