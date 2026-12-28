import { resolve } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createRenderer, createSSRApp, defineComponent, h, nextTick, reactive, ref, watch } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import * as reconcileRuleForm from '../reconcileRuleForm'
import ReconcileModelEditor from '../ReconcileModelEditor.vue'

const editorFile = resolve(import.meta.dirname, '../ReconcileModelEditor.vue')

const calls = vi.hoisted(() => [] as Record<string, unknown>[])
const createSpy = vi.hoisted(() => vi.fn(async () => ({ id: 99 })))
vi.mock('@/utils/formFeedback', () => ({ saveErrorMessage: () => '' }))
vi.mock('@/composables/finance/useFinanceInvoices', () => ({ useFinancePartnerOptions: () => ({ data: ref({ items: [] }), isFetching: ref(false) }) }))
vi.mock('@/composables/finance/useFinanceRecords', () => ({
  useSetupTaxes: (params: Record<string, unknown>) => {
    calls.push(params)
    return { data: ref({ items: params.include_ancestors === 'true' ? [{ id: 7, name: 'Parent VAT' }] : [] }), isFetching: ref(false) }
  },
  useSetupJournals: () => ({ data: ref({ items: [] }), isFetching: ref(false) }),
  useCreateSetupReconcileModel: () => ({ mutateAsync: createSpy, isPending: ref(false) }),
  usePatchSetupReconcileModel: () => ({ mutateAsync: vi.fn(), isPending: ref(false) }),
}))
vi.mock('../../AccountPicker.vue', () => ({ default: { render: () => null } }))
vi.mock('../../invoices/PartnerPicker.vue', () => ({ default: { render: () => null } }))
vi.mock('../../assets/AssetAnalyticEditor.vue', () => ({ default: { render: () => null } }))
afterEach(() => { calls.length = 0; createSpy.mockReset(); createSpy.mockResolvedValue({ id: 99 }); vi.unstubAllGlobals() })

interface HostNode {
  tag?: string
  text?: string
  props: Record<string, unknown>
  style: Record<string, string>
  children: HostNode[]
  parent: HostNode | null
}
const walk = (node: HostNode): HostNode[] => [node, ...node.children.flatMap(walk)]
const textOf = (node: HostNode): string => (node.text ?? '') + node.children.map(textOf).join('')

function mountInteractive(plainProps: { activeStep?: 'conditions' | 'lines' } = {}) {
  const props = reactive(plainProps)
  const formRef = ref<{ validateStep: (step: 'conditions' | 'lines') => boolean; submit: () => Promise<void>; isPending: unknown } | null>(null)
  const onDone = vi.fn()
  const onCancel = vi.fn()
  const onNext = vi.fn()
  const onPrev = vi.fn()
  const onErrorStep = vi.fn()

  const pass = defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => h('div', attrs, slots.default?.()) })
  const AccountPickerStub = defineComponent({
    inheritAttrs: false,
    props: ['modelValue'],
    emits: ['update:modelValue'],
    setup: (p, { attrs, emit }) => () => h('input', { ...attrs, value: p.modelValue, onPick: (v: number) => emit('update:modelValue', v) }),
  })
  const stubs: Record<string, ReturnType<typeof defineComponent>> = {
    ...(DEFAULT_STUBS as Record<string, ReturnType<typeof defineComponent>>),
    UForm: defineComponent({ inheritAttrs: false, emits: ['submit'], setup: (_, { attrs, slots, emit }) => () => h('form', { ...attrs, onSubmit: () => emit('submit') }, slots.default?.()) }),
    UFormField: pass,
    SharedSubCard: pass,
    SharedFormSection: pass,
    SharedFormActions: pass,
    SharedUnsavedChanges: defineComponent({ setup: () => () => null }),
    UInput: defineComponent({
      inheritAttrs: false,
      props: ['modelValue'],
      emits: ['update:modelValue'],
      setup: (p, { attrs, emit }) => () => h('input', { ...attrs, value: p.modelValue, onInput: (v: unknown) => emit('update:modelValue', v) }),
    }),
    USelect: defineComponent({
      inheritAttrs: false,
      props: ['modelValue'],
      emits: ['update:modelValue'],
      setup: (p, { attrs, emit }) => () => h('select', { ...attrs, value: p.modelValue, onPick: (v: unknown) => emit('update:modelValue', v) }),
    }),
    USelectMenu: defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => h('select', attrs) }),
    UButton: defineComponent({
      inheritAttrs: false,
      props: ['label', 'disabled', 'type'],
      setup: (p, { attrs }) => () => h('button', { ...attrs, type: p.type || 'button', disabled: p.disabled }, p.label),
    }),
    UAlert: defineComponent({
      inheritAttrs: false,
      props: ['title', 'description'],
      setup: (p, { attrs }) => () => h('div', { ...attrs, role: 'alert' }, [p.title, p.description]),
    }),
  }

  const comp = loadShared(editorFile, {
    globals: {
      reactive,
      nextTick,
      useAccess: () => ({ can: () => true }),
      useTenantSections: () => ref({ 'finance.analytic': false }),
    },
    stubs,
    modules: {
      '@vueuse/core': { refDebounced: (source: unknown) => source },
      '@/utils/formFeedback': { saveErrorMessage: () => '' },
      '@/composables/finance/useFinanceInvoices': { useFinancePartnerOptions: () => ({ data: ref({ items: [] }), isFetching: ref(false) }) },
      '@/composables/finance/useFinanceRecords': {
        useSetupTaxes: () => ({ data: ref({ items: [] }), isFetching: ref(false) }),
        useSetupJournals: () => ({ data: ref({ items: [] }), isFetching: ref(false) }),
        useCreateSetupReconcileModel: () => ({ mutateAsync: createSpy, isPending: ref(false) }),
        usePatchSetupReconcileModel: () => ({ mutateAsync: vi.fn(), isPending: ref(false) }),
      },
      '../AccountPicker.vue': { __esModule: true, default: AccountPickerStub },
      '../invoices/PartnerPicker.vue': { __esModule: true, default: defineComponent({ setup: () => () => null }) },
      '../bank/reconcileModel': { canBookRuleLineTo: () => true },
      '../assets/AssetAnalyticEditor.vue': { __esModule: true, default: defineComponent({ setup: () => () => null }) },
      './reconcileRuleForm': reconcileRuleForm,
    },
  })

  const root: HostNode = { tag: 'root', props: {}, style: {}, children: [], parent: null }
  const makeNode = (tag?: string, text?: string): HostNode => ({ tag, text, props: {}, style: {}, children: [], parent: null })
  const renderer = createRenderer<HostNode, HostNode>({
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
    render: () => h(comp, { ...props, ref: formRef, onDone, onCancel, onNext, onPrev, onErrorStep }),
  })
  for (const [tag, stub] of Object.entries(stubs)) app.component(tag, stub)
  app.mount(root)
  const byTestId = (id: string) => walk(root).find(node => node.props['data-testid'] === id)
  const byId = (id: string) => walk(root).find(node => node.props.id === id)
  return { root, props, formRef, onDone, onCancel, onNext, onPrev, onErrorStep, byTestId, byId, unmount: () => app.unmount() }
}

it('offers shared parent taxes to a reconciliation rule in a branch', async () => {
  for (const [name, value] of Object.entries({ ref, computed, reactive, watch, nextTick })) vi.stubGlobal(name, value)
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  vi.stubGlobal('useAccess', () => ({ can: () => true }))
  vi.stubGlobal('useTenantSections', () => ref({ 'finance.analytic': false }))
  const app = createSSRApp(ReconcileModelEditor)
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  for (const name of ['UForm', 'UFormField', 'SharedSubCard', 'SharedFormSection', 'SharedFormActions']) app.component(name, pass)
  for (const name of ['SharedUnsavedChanges', 'UInput', 'UButton', 'UCheckbox', 'UAlert']) app.component(name, { render: () => null })
  const renderedTaxes: string[] = []
  app.component('USelectMenu', defineComponent({ props: ['items'], setup: p => () => { renderedTaxes.push(JSON.stringify(p.items)); return null } }))
  app.component('USelect', defineComponent({ props: ['items'], setup: p => () => { renderedTaxes.push(JSON.stringify(p.items)); return null } }))
  await renderToString(app)
  expect(calls[0]).toMatchObject({ include_ancestors: 'true' })
  expect(renderedTaxes.some(items => items.includes('Parent VAT'))).toBe(true)
})

describe('ReconcileModelEditor stepped mode', () => {
  it('shows only the active step via v-show, validates conditions independently, intercepts next, and maps 422 errors', async () => {
    const form = mountInteractive({ activeStep: 'conditions' })
    try {
      expect(form.byTestId('finance-record-reconcile-model-step-conditions')!.style.display).toBeFalsy()
      expect(form.byTestId('finance-record-reconcile-model-step-lines')!.style.display).toBe('none')
      expect(form.byTestId('finance-record-reconcile-model-cancel')).toBeDefined()
      expect(form.byTestId('finance-record-reconcile-model-prev')).toBeUndefined()
      expect(form.byTestId('finance-record-reconcile-model-next')).toBeDefined()
      expect(form.byTestId('finance-record-reconcile-model-save')).toBeUndefined()

      // Step 1 validation catches missing name then missing condition
      expect(form.formRef.value!.validateStep('conditions')).toBe(false)
      expect(textOf(form.byTestId('finance-record-reconcile-model-problem')!)).toContain('problems.name')

      ;(form.byId('finance-record-reconcile-model-name')!.props.onInput as (v: string) => void)('Bank fee rule')
      await nextTick()
      expect(form.formRef.value!.validateStep('conditions')).toBe(false)
      expect(textOf(form.byTestId('finance-record-reconcile-model-problem')!)).toContain('problems.condition')

      ;(form.byId('finance-record-reconcile-model-label-mode')!.props.onPick as (v: string) => void)('contains')
      await nextTick()
      ;(form.byId('finance-record-reconcile-model-label-param')!.props.onInput as (v: string) => void)('fee')
      await nextTick()
      expect(form.formRef.value!.validateStep('conditions')).toBe(true)
      expect(form.byTestId('finance-record-reconcile-model-problem')).toBeUndefined()

      // Submitting on step 1 emits next instead of calling create
      ;(form.byTestId('finance-record-reconcile-model-form')!.props.onSubmit as () => void)()
      await nextTick()
      expect(form.onNext).toHaveBeenCalledTimes(1)
      expect(createSpy).not.toHaveBeenCalled()

      // Move to step 2 (lines): Prev + Save shown; account required
      form.props.activeStep = 'lines'
      await nextTick()
      expect(form.byTestId('finance-record-reconcile-model-step-conditions')!.style.display).toBe('none')
      expect(form.byTestId('finance-record-reconcile-model-step-lines')!.style.display).toBeFalsy()
      expect(form.byTestId('finance-record-reconcile-model-prev')).toBeDefined()
      expect(form.byTestId('finance-record-reconcile-model-save')!.props.disabled).toBe(true)
      expect(form.formRef.value!.validateStep('lines')).toBe(false)
      ;(form.byTestId('finance-record-reconcile-model-prev')!.props.onClick as () => void)()
      expect(form.onPrev).toHaveBeenCalledTimes(1)

      ;(form.byId('finance-record-reconcile-model-account-0')!.props.onPick as (v: number) => void)(40)
      await nextTick()
      expect(form.formRef.value!.validateStep('lines')).toBe(true)
      expect(form.byTestId('finance-record-reconcile-model-save')!.props.disabled).toBe(false)

      // Server 422 on match_label_param emits error-step('conditions') and keeps alert outside v-show
      createSpy.mockRejectedValueOnce({ status: 422, field: 'match_label_param', message: 'bad regex' })
      await (form.byTestId('finance-record-reconcile-model-form')!.props.onSubmit as () => Promise<void>)()
      await nextTick()
      expect(form.onErrorStep).toHaveBeenCalledWith('conditions')
      expect(form.byTestId('finance-record-reconcile-model-error')).toBeDefined()

      // Retrying succeeds and emits done
      await (form.byTestId('finance-record-reconcile-model-form')!.props.onSubmit as () => Promise<void>)()
      await nextTick()
      expect(form.onDone).toHaveBeenCalledTimes(1)
    } finally {
      form.unmount()
    }

    // Non-stepped mode (edit page): both blocks remain visible
    const full = mountInteractive()
    try {
      expect(full.byTestId('finance-record-reconcile-model-step-conditions')!.style.display).toBeFalsy()
      expect(full.byTestId('finance-record-reconcile-model-step-lines')!.style.display).toBeFalsy()
      expect(full.byTestId('finance-record-reconcile-model-next')).toBeUndefined()
      expect(full.byTestId('finance-record-reconcile-model-save')).toBeDefined()
    } finally {
      full.unmount()
    }
  })
})
