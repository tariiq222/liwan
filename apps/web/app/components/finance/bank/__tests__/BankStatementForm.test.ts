import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../../composables/useApi'
import * as bankDraft from '../bankDraft'

const formFile = resolve(import.meta.dirname, '../BankStatementForm.vue')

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

function mountForm(plainProps: { activeStep?: 'details' | 'lines' } = {}, createImpl?: () => Promise<unknown>) {
  const props = Vue.reactive({ backTo: '/finance/bank/statements', ...plainProps })
  const formRef = Vue.ref<{ validateStep: (step: 'details' | 'lines') => boolean; submit: () => Promise<void>; isPending: Vue.ComputedRef<boolean> } | null>(null)
  const createMutate = vi.fn(createImpl ?? (async () => ({ id: 42 })))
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
    setup: (fieldProps, { attrs, slots }) => () => Vue.h('div', { ...attrs, 'data-field': fieldProps.name, 'data-error': fieldProps.error ?? '' }, [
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
      onInput: (value: string) => emit('update:modelValue', value),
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
      '@/composables/finance/useFinanceBank': {
        useCreateFinanceBankStatement: () => ({ mutateAsync: createMutate, isPending: Vue.ref(false) }),
        useFinanceBankJournals: () => ({
          data: Vue.ref({ items: [{ id: 3, name: 'Main Bank', currency: 'SAR' }] }),
          isLoading: Vue.ref(false),
          error: Vue.ref(null),
          refetch: vi.fn(),
        }),
      },
      '../invoices/formatAmount': { formatAmount: String },
      '../invoices/PartnerPicker.vue': { __esModule: true, default: pass('div') },
      './bankDraft': bankDraft,
      '../financeErrors': { financeErrorMessage: (cause: unknown) => cause instanceof Error ? cause.message : 'err' },
      './bankErrors': { bankErrorKey: () => null },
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

describe('BankStatementForm stepped mode', () => {
  it('toggles step containers with v-show, renders stepped actions, and keeps full-page mode stacked', async () => {
    const stepped = mountForm({ activeStep: 'details' })
    try {
      expect(stepped.byTestId('finance-bank-step-details')!.style.display).toBeFalsy()
      expect(stepped.byTestId('finance-bank-step-lines')!.style.display).toBe('none')
      expect(stepped.byTestId('finance-bank-cancel')).toBeDefined()
      expect(stepped.byTestId('finance-bank-prev')).toBeUndefined()
      expect(stepped.byTestId('finance-bank-next')).toBeDefined()
      expect(stepped.byTestId('finance-bank-submit')).toBeUndefined()

      stepped.props.activeStep = 'lines'
      await Vue.nextTick()
      expect(stepped.byTestId('finance-bank-step-details')!.style.display).toBe('none')
      expect(stepped.byTestId('finance-bank-step-lines')!.style.display).toBeFalsy()
      expect(stepped.byTestId('finance-bank-prev')).toBeDefined()
      expect(stepped.byTestId('finance-bank-next')).toBeUndefined()
      expect(stepped.byTestId('finance-bank-submit')).toBeDefined()
      ;(stepped.byTestId('finance-bank-prev')!.props.onClick as () => void)()
      expect(stepped.onPrev).toHaveBeenCalledTimes(1)
    } finally {
      stepped.unmount()
    }

    const full = mountForm()
    try {
      expect(full.byTestId('finance-bank-step-details')!.style.display).toBeFalsy()
      expect(full.byTestId('finance-bank-step-lines')!.style.display).toBeFalsy()
      expect(full.byTestId('finance-bank-next')).toBeUndefined()
      expect(full.byTestId('finance-bank-submit')).toBeDefined()
    } finally {
      full.unmount()
    }
  })

  it('validates details without tripping line errors prematurely and intercepts non-last submit', async () => {
    const form = mountForm({ activeStep: 'details' })
    try {
      // Details step is valid with auto-selected journal and today's date even while line 0 is empty.
      expect(form.formRef.value!.validateStep('details')).toBe(true)
      await Vue.nextTick()
      expect(form.byTestId('error-finance-bank-line-label-0')).toBeUndefined()

      // Invalid opening balance blocks details step
      ;(form.byId('finance-bank-balance-start')!.props.onInput as (v: string) => void)('not-a-number')
      await Vue.nextTick()
      expect(form.formRef.value!.validateStep('details')).toBe(false)
      await Vue.nextTick()
      expect(textOf(form.byTestId('error-finance-bank-balance-start')!)).toContain('financeBank.form.numberInvalid')
      expect(form.byTestId('error-finance-bank-line-label-0')).toBeUndefined()

      ;(form.byId('finance-bank-balance-start')!.props.onInput as (v: string) => void)('100')
      await Vue.nextTick()
      expect(form.formRef.value!.validateStep('details')).toBe(true)

      // Submitting on details step emits next instead of calling create
      ;(form.byTestId('finance-bank-form')!.props.onSubmit as () => void)()
      await Vue.nextTick()
      expect(form.onNext).toHaveBeenCalledTimes(1)
      expect(form.createMutate).not.toHaveBeenCalled()
    } finally {
      form.unmount()
    }
  })

  it('validates lines on step 2, submits, and maps server field errors to the owning step', async () => {
    const form = mountForm({ activeStep: 'lines' })
    try {
      // Empty line fails lines validation
      expect(form.formRef.value!.validateStep('lines')).toBe(false)
      await Vue.nextTick()
      expect(form.byTestId('error-finance-bank-line-label-0')).toBeDefined()

      // Fill line 0 label and amount
      const lineInputs = walk(form.byTestId('finance-bank-line-0')!).filter(node => node.tag === 'input')
      ;(lineInputs[1]!.props.onInput as (v: string) => void)('Bank fee')
      ;(lineInputs[2]!.props.onInput as (v: string) => void)('-25')
      await Vue.nextTick()
      expect(form.formRef.value!.validateStep('lines')).toBe(true)

      // Server 422 on date emits error-step('details') and keeps top-level error alert visible outside v-show
      form.createMutate.mockRejectedValueOnce(new ApiError(422, 'invalid', 'Date is locked', 'date'))
      await (form.byTestId('finance-bank-form')!.props.onSubmit as () => Promise<void>)()
      await Vue.nextTick()
      expect(form.onErrorStep).toHaveBeenCalledWith('details')
      expect(textOf(form.byTestId('finance-bank-form-error')!)).toContain('Date is locked')

      // Retrying succeeds and emits saved
      await (form.byTestId('finance-bank-form')!.props.onSubmit as () => Promise<void>)()
      await Vue.nextTick()
      expect(form.onSaved).toHaveBeenCalledWith(42)
    } finally {
      form.unmount()
    }
  })
})
