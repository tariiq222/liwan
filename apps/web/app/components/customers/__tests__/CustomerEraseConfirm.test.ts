import { resolve } from 'node:path'
import * as Vue from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import * as formatDates from '../../../../../../packages/ui/app/utils/formatDate'

const focusFormField = vi.fn()

// A control that hands its `update:modelValue` to the test, as the user's choice would.
const control = (tag: string) => Vue.defineComponent({
  inheritAttrs: false,
  emits: ['update:modelValue'],
  setup: (_, { attrs, emit }) => () => Vue.h(tag, { ...attrs, choose: (value: unknown) => emit('update:modelValue', value) }),
})
const Field = Vue.defineComponent({
  inheritAttrs: false,
  props: { label: String, help: String, error: String },
  setup: (props, { attrs, slots }) => () => Vue.h('field', { ...attrs, 'data-label': props.label, 'data-help': props.help, 'data-error': props.error }, slots.default?.()),
})
const Confirm = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => Vue.h('confirm', { ...attrs, 'data-testid': 'confirm-step' }, slots.default?.()),
})

const settle = () => new Promise(resolve => setTimeout(resolve))

function mount(props: Record<string, unknown> = {}) {
  const submitted = vi.fn()
  const options = {
    modules: {
      '@liwan/contracts': { CUSTOMER_PRIVACY_REASON_MAX: 500 },
      '@liwan/ui/app/utils/formatDate': formatDates,
      '@liwan/ui/app/utils/formErrors': { focusFormField },
    },
  }
  const Component = loadShared(resolve(import.meta.dirname, '../CustomerEraseConfirm.vue'), options)
  const state = Vue.reactive<Record<string, unknown>>({ customerName: 'Mona', onConfirm: submitted, ...props })
  const app = hostRenderer.createApp({ render: () => Vue.h(Component, { ...state }) })
  const stubs = { ...DEFAULT_STUBS, SharedInlineConfirm: Confirm, SharedDateField: control('date-field'), UFormField: Field, UInput: control('text-input'), UTextarea: control('text-area') }
  for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
  const host = createHostNode()
  app.mount(host)
  const byId = (id: string) => findNode(host, node => node.props['data-testid'] === id)!
  const field = () => findNode(host, node => node.props['data-label'] === 'customers.privacy.erase.confirm.receivedLabel')!
  const choose = async (id: string, value: unknown) => {
    ;(byId(id).props.choose as (value: unknown) => void)(value)
    await Vue.nextTick()
  }
  return {
    submitted,
    async update(changes: Record<string, unknown>) {
      Object.assign(state, changes)
      await settle()
    },
    field: (name: string) => findNode(host, node => node.props['data-field'] === name),
    choose,
    date: () => byId('customer-erase-received'),
    dateHelp: () => field().props['data-help'],
    dateError: () => field().props['data-error'],
    async submit() {
      await choose('customer-erase-reason', 'request')
      await choose('customer-erase-name', 'Mona')
      ;(byId('confirm-step').props.onConfirm as () => void)()
    },
  }
}

describe('CustomerEraseConfirm receipt day', () => {
  // Half past eleven at night, local time: the browser's own day, whatever its UTC day is.
  beforeEach(() => { vi.useFakeTimers({ toFake: ['Date'] }); vi.setSystemTime(new Date(2026, 2, 10, 23, 30)) })
  afterEach(() => { vi.useRealTimers() })
  const values = { reason: 'request', confirmation: 'Mona' }
  const modelOf = (props: Record<string, unknown>) => props['model-value'] ?? props.modelValue

  it('starts empty, says what that records and sends no day', async () => {
    const form = mount()
    await Vue.nextTick()
    expect(modelOf(form.date().props)).toBeNull()
    expect(form.dateHelp()).toBe('customers.privacy.erase.confirm.receivedHint')
    await form.submit()
    expect(form.submitted.mock.calls).toEqual([[values]])
  })

  it('offers no day after today', async () => {
    const form = mount()
    await Vue.nextTick()
    expect(form.date().props['max-value'] ?? form.date().props.maxValue).toBe('2026-03-10')
  })

  it.each(['2026-03-01', '2026-03-10'])('sends the chosen day %s', async (day) => {
    const form = mount()
    await form.choose('customer-erase-received', day)
    await form.submit()
    expect(form.submitted.mock.calls).toEqual([[{ ...values, received_on: day }]])
  })

  it('sends no day once the field is cleared', async () => {
    const form = mount()
    await form.choose('customer-erase-received', '2026-03-01')
    await form.choose('customer-erase-received', null)
    expect(modelOf(form.date().props)).toBeNull()
    await form.submit()
    expect(form.submitted.mock.calls).toEqual([[values]])
  })

  it('shows the server refusal on the date field and lets an earlier day be sent', async () => {
    expect(mount().dateError()).toBeUndefined()
    const form = mount({ receivedRefused: true })
    expect(form.dateError()).toBe('customers.privacy.erase.confirm.receivedLater')
    await form.choose('customer-erase-received', '2026-03-09')
    await form.submit()
    expect(form.submitted.mock.calls).toEqual([[{ ...values, received_on: '2026-03-09' }]])
  })
})

describe('CustomerEraseConfirm focus after a server refusal', () => {
  beforeEach(() => { focusFormField.mockClear() })

  it.each([['receivedRefused', 'received'], ['reasonRefused', 'reason'], ['nameRefused', 'confirmation']])('moves to the refused field once loading ends (%s)', async (prop, field) => {
    const form = mount()
    await form.update({ pending: true })
    await form.update({ [prop]: true })
    expect(focusFormField).not.toHaveBeenCalled()
    await form.update({ pending: false })
    expect(focusFormField.mock.calls).toEqual([[expect.anything(), field]])
    expect(form.field(field)).toBeTruthy()
  })

  it('takes focus nowhere while nothing is refused', async () => {
    const form = mount()
    await form.update({ pending: true })
    await form.update({ pending: false })
    expect(focusFormField).not.toHaveBeenCalled()
  })

  it('drops the help of the date field while its error shows', async () => {
    const form = mount({ receivedRefused: true })
    expect(form.dateHelp()).toBeUndefined()
  })
})
