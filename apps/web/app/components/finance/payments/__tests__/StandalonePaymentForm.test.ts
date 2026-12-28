import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../../composables/useApi'
import * as paymentModel from '../paymentModel'

const formFile = resolve(import.meta.dirname, '../StandalonePaymentForm.vue')

interface HostNode {
  tag?: string
  text?: string
  props: Record<string, unknown>
  style: Record<string, string>
  children: HostNode[]
  parent: HostNode | null
}

function walk(node: HostNode): HostNode[] {
  return [node, ...node.children.flatMap(walk)]
}

function textOf(node: HostNode): string {
  return (node.text ?? '') + node.children.map(textOf).join('')
}

function mountForm(plainProps: { activeStep?: 'party' | 'payment' } = {}, createImpl?: () => Promise<unknown>) {
  const props = Vue.reactive({ backTo: '/finance/payments', ...plainProps })
  const formRef = Vue.ref<{ validateStep: (step: 'party' | 'payment') => boolean; submit: () => Promise<void>; isPending: Vue.ComputedRef<boolean> } | null>(null)
  const createMutate = vi.fn(createImpl ?? (async () => ({ id: 77, state: 'in_process' })))
  const onSaved = vi.fn()
  const onNext = vi.fn()
  const onPrev = vi.fn()
  const onErrorStep = vi.fn()

  const pass = (tag = 'div') => Vue.defineComponent({
    inheritAttrs: false,
    setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()),
  })
  const UForm = Vue.defineComponent({
    inheritAttrs: false,
    emits: ['submit'],
    setup: (_, { attrs, slots, emit }) => () => Vue.h('form', { ...attrs, onSubmit: () => emit('submit') }, slots.default?.()),
  })
  const UFormField = Vue.defineComponent({
    inheritAttrs: false,
    props: ['name', 'label', 'error'],
    setup: (fieldProps, { attrs, slots }) => () => Vue.h('div', { ...attrs, 'data-field': fieldProps.name }, [
      slots.default?.(),
      fieldProps.error ? Vue.h('p', { role: 'alert', 'data-testid': `error-${fieldProps.name}` }, fieldProps.error) : null,
    ]),
  })
  const UInput = Vue.defineComponent({
    inheritAttrs: false,
    props: ['modelValue', 'disabled'],
    emits: ['update:modelValue'],
    setup: (inputProps, { attrs, emit }) => () => Vue.h('input', {
      ...attrs,
      value: inputProps.modelValue,
      disabled: inputProps.disabled,
      onInput: (value: unknown) => emit('update:modelValue', value),
    }),
  })
  const UButton = Vue.defineComponent({
    inheritAttrs: false,
    props: ['label', 'disabled', 'type'],
    setup: (btnProps, { attrs }) => () => Vue.h('button', { ...attrs, type: btnProps.type || 'button', disabled: btnProps.disabled }, btnProps.label),
  })
  const UAlert = Vue.defineComponent({
    inheritAttrs: false,
    props: ['title'],
    setup: (alertProps, { attrs }) => () => Vue.h('div', { ...attrs, role: 'alert' }, alertProps.title),
  })
  const stubs: Record<string, Vue.Component> = {
    ...DEFAULT_STUBS,
    SharedUnsavedChanges: Vue.defineComponent({ props: ['dirty'], setup: () => () => null }),
    SharedFormSection: pass('section'),
    SharedFormActions: pass('div'),
    SharedPageState: pass('div'),
    SharedDateField: UInput,
    UForm,
    UFormField,
    USelect: UInput,
    UInput,
    UButton,
    UAlert,
  }

  const comp = loadShared(formFile, {
    globals: { reactive: Vue.reactive, nextTick: Vue.nextTick },
    stubs,
    modules: {
      '@/composables/useApi': { ApiError },
      '@/composables/finance/useFinancePayments': {
        useCreateStandalonePayment: () => ({ mutateAsync: createMutate, isPending: Vue.ref(false) }),
        useFinancePaymentJournals: () => ({
          data: Vue.ref([{ id: 3, name: 'Main Bank', currency: 'SAR' }]),
          isLoading: Vue.ref(false),
          error: Vue.ref(null),
          refetch: vi.fn(),
        }),
      },
      '../financeErrors': { financeErrorMessage: (cause: unknown) => cause instanceof Error ? cause.message : 'err' },
      '../invoices/invoiceErrors': { financeErrorKey: () => null },
      '../invoices/PartnerPicker.vue': { __esModule: true, default: UInput },
      './paymentModel': paymentModel,
    },
  })

  const root: HostNode = { tag: 'root', props: {}, style: {}, children: [], parent: null }
  const makeNode = (tag?: string, text?: string): HostNode => ({ tag, text, props: {}, style: {}, children: [], parent: null })
  const renderer = Vue.createRenderer<HostNode, HostNode>({
    patchProp(el, key, _prev, next) { el.props[key] = next },
    insert(child, parent, anchor) {
      if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1)
      child.parent = parent
      const idx = anchor ? parent.children.indexOf(anchor) : -1
      if (idx >= 0) parent.children.splice(idx, 0, child)
      else parent.children.push(child)
    },
    remove(child) {
      if (!child.parent) return
      const idx = child.parent.children.indexOf(child)
      if (idx >= 0) child.parent.children.splice(idx, 1)
      child.parent = null
    },
    createElement: tag => makeNode(tag),
    createText: text => makeNode(undefined, text),
    createComment: () => makeNode(),
    setText(node, text) { node.text = text },
    setElementText(node, text) {
      for (const child of node.children) child.parent = null
      node.children = []
      node.text = text
    },
    parentNode: node => node.parent,
    nextSibling(node) {
      if (!node.parent) return null
      const idx = node.parent.children.indexOf(node)
      return idx >= 0 ? (node.parent.children[idx + 1] ?? null) : null
    },
  })
  const app = renderer.createApp({
    render: () => Vue.h(comp, { ...props, ref: formRef, onSaved, onNext, onPrev, onErrorStep }),
  })
  for (const [tag, stub] of Object.entries(stubs)) app.component(tag, stub)
  app.mount(root)
  const byTestId = (id: string) => walk(root).find(node => node.props['data-testid'] === id)
  const byId = (id: string) => walk(root).find(node => node.props.id === id)
  return { root, props, formRef, createMutate, onSaved, onNext, onPrev, onErrorStep, byTestId, byId, unmount: () => app.unmount() }
}

describe('StandalonePaymentForm stepped mode', () => {
  it('shows only the active step with v-show and switches actions across steps', async () => {
    const stepped = mountForm({ activeStep: 'party' })
    try {
      expect(stepped.byTestId('finance-standalone-payment-step-party')!.style.display).toBeFalsy()
      expect(stepped.byTestId('finance-standalone-payment-step-payment')!.style.display).toBe('none')
      expect(stepped.byTestId('finance-standalone-payment-cancel')).toBeDefined()
      expect(stepped.byTestId('finance-standalone-payment-prev')).toBeUndefined()
      expect(stepped.byTestId('finance-standalone-payment-next')).toBeDefined()
      expect(stepped.byTestId('finance-standalone-payment-submit')).toBeUndefined()

      stepped.props.activeStep = 'payment'
      await Vue.nextTick()
      expect(stepped.byTestId('finance-standalone-payment-step-party')!.style.display).toBe('none')
      expect(stepped.byTestId('finance-standalone-payment-step-payment')!.style.display).toBeFalsy()
      expect(stepped.byTestId('finance-standalone-payment-prev')).toBeDefined()
      expect(stepped.byTestId('finance-standalone-payment-next')).toBeUndefined()
      expect(stepped.byTestId('finance-standalone-payment-submit')).toBeDefined()
      ;(stepped.byTestId('finance-standalone-payment-prev')!.props.onClick as () => void)()
      expect(stepped.onPrev).toHaveBeenCalledTimes(1)
    } finally {
      stepped.unmount()
    }

    const full = mountForm()
    try {
      expect(full.byTestId('finance-standalone-payment-step-party')!.style.display).toBeFalsy()
      expect(full.byTestId('finance-standalone-payment-step-payment')!.style.display).toBeFalsy()
      expect(full.byTestId('finance-standalone-payment-next')).toBeUndefined()
      expect(full.byTestId('finance-standalone-payment-submit')).toBeDefined()
    } finally {
      full.unmount()
    }
  })

  it('validates party independently, intercepts step 1 submit, and maps server errors to owning step', async () => {
    const form = mountForm({ activeStep: 'party' })
    try {
      // Party validation requires partnerId without tripping amount errors
      expect(form.formRef.value!.validateStep('party')).toBe(false)
      await Vue.nextTick()
      expect(form.byTestId('error-finance-standalone-partner')).toBeDefined()
      expect(form.byTestId('error-finance-standalone-amount')).toBeUndefined()

      ;(form.byId('finance-standalone-partner')!.props.onInput as (v: number) => void)(15)
      await Vue.nextTick()
      expect(form.formRef.value!.validateStep('party')).toBe(true)

      // Submitting on step 1 emits next instead of calling API
      ;(form.byTestId('finance-standalone-payment-form')!.props.onSubmit as () => void)()
      await Vue.nextTick()
      expect(form.onNext).toHaveBeenCalledTimes(1)
      expect(form.createMutate).not.toHaveBeenCalled()

      // Step 2: amount is required
      form.props.activeStep = 'payment'
      await Vue.nextTick()
      expect(form.formRef.value!.validateStep('payment')).toBe(false)
      await Vue.nextTick()
      expect(form.byTestId('error-finance-standalone-amount')).toBeDefined()

      ;(form.byId('finance-standalone-amount')!.props.onInput as (v: string) => void)('500')
      await Vue.nextTick()
      expect(form.formRef.value!.validateStep('payment')).toBe(true)

      // Server 422 on partner_id maps back to 'party' and shows top-level error outside v-show
      form.createMutate.mockRejectedValueOnce(new ApiError(422, 'invalid', 'Partner inactive', 'partner_id'))
      await (form.byTestId('finance-standalone-payment-form')!.props.onSubmit as () => Promise<void>)()
      await Vue.nextTick()
      expect(form.onErrorStep).toHaveBeenCalledWith('party')
      expect(textOf(form.byTestId('finance-standalone-payment-error')!)).toContain('Partner inactive')

      // Retrying succeeds and emits saved
      await (form.byTestId('finance-standalone-payment-form')!.props.onSubmit as () => Promise<void>)()
      await Vue.nextTick()
      expect(form.onSaved).toHaveBeenCalledWith(expect.objectContaining({ id: 77 }))
    } finally {
      form.unmount()
    }
  })
})
