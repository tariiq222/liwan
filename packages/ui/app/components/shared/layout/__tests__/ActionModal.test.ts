import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { defineComponent, h, type App, type Component } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useActionSteps, type ActionStep } from '../../../../composables/useActionSteps'
import { registerActionModal } from '../../../../composables/usePageHeader'
import { FORM_ACTIONS_HOST } from '../../../../utils/formActions'
import { createHostNode, findNode, findNodes, hostRenderer, type HostNode } from '../../../../../test/helpers/hostRenderer'

const mountedApps: App[] = []
const modalCount = Vue.ref(0)
let router: ReturnType<typeof createRouter>

const ProgressStub = defineComponent({
  props: { value: Number, size: String, label: String },
  setup(props) {
    return () => h('div', { 'data-slot': 'progress', 'data-value': props.value, 'aria-label': props.label })
  },
})

function loadActionModal(): Component {
  const sourcePath = resolve(dirname(fileURLToPath(import.meta.url)), '../ActionModal.vue')
  const descriptor = parse(readFileSync(sourcePath, 'utf8'), { filename: sourcePath }).descriptor
  const compiled = compileScript(descriptor, { id: 'action-modal-test', inlineTemplate: true }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
    .replace('export default', 'return')
  const runnable = ts.transpileModule(compiled, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None },
  }).outputText
  const bindings: Record<string, unknown> = {
    ...Object.fromEntries(Object.entries(Vue).filter(([name]) => /^[a-zA-Z_$][a-zA-Z0-9_$]*$/.test(name)).map(([name, value]) => [`_${name}`, value])),
    computed: Vue.computed,
    ref: Vue.ref,
    watch: Vue.watch,
    useId: Vue.useId,
    provide: Vue.provide,
    useSlots: Vue.useSlots,
    useAttrs: Vue.useAttrs,
    onMounted: Vue.onMounted,
    onBeforeUnmount: Vue.onBeforeUnmount,
    SharedProgress: ProgressStub,
    useActionSteps,
    FORM_ACTIONS_HOST,
    registerActionModal,
    usePageHeader: () => undefined,
    useI18n: () => ({
      t: (key: string, params: Record<string, unknown> = {}) =>
        key + (Object.keys(params).length ? `:${JSON.stringify(params)}` : ''),
      localeProperties: Vue.ref({ dir: 'rtl' }),
    }),
    useRouter: () => router,
  }
  return new Function(...Object.keys(bindings), runnable)(...Object.values(bindings)) as Component
}

function registerUiStubs(
  app: App,
  hooks?: {
    onModalRender?: (props: Record<string, unknown>, emit: (event: string, ...args: unknown[]) => void) => void
    onStepperRender?: (props: Record<string, unknown>, emit: (event: string, ...args: unknown[]) => void) => void
  },
) {
  app.component('UButton', defineComponent({
    inheritAttrs: false,
    props: { label: String, disabled: Boolean, loading: Boolean, icon: String, trailingIcon: String },
    setup(props, { attrs, slots }) {
      return () => h('button', {
        ...attrs,
        disabled: props.disabled || undefined,
        'data-loading': props.loading || undefined,
      }, slots.default ? slots.default() : props.label)
    },
  }))
  app.component('UIcon', defineComponent({
    inheritAttrs: false,
    props: { name: String },
    setup(props, { attrs }) {
      return () => h('span', { ...attrs, 'data-icon': props.name })
    },
  }))
  app.component('UStepper', defineComponent({
    inheritAttrs: false,
    props: { modelValue: [String, Number], items: Array, linear: Boolean, size: String, orientation: String },
    emits: ['update:modelValue'],
    setup(props, { attrs, slots, emit }) {
      return () => {
        hooks?.onStepperRender?.(props as Record<string, unknown>, emit as (event: string, ...args: unknown[]) => void)
        const items = (props.items ?? []) as Array<Record<string, unknown>>
        return h('div', {
          ...attrs,
          'data-testid': 'u-stepper',
          'data-model-value': props.modelValue,
          'data-linear': String(props.linear),
        }, items.map(item => h('button', {
          type: 'button',
          'data-stepper-item': item.value,
          'data-step-status': item.stepStatus,
          disabled: Boolean(item.disabled) || undefined,
          onClick: () => { if (!item.disabled) emit('update:modelValue', item.value) },
        }, [
          slots.indicator?.({ item }),
          String(item.title ?? ''),
        ])))
      }
    },
  }))
  app.component('UModal', defineComponent({
    inheritAttrs: false,
    props: { open: Boolean, title: String, description: String, dismissible: Boolean, close: [Boolean, Object], ui: Object, content: Object },
    emits: ['update:open'],
    setup(props, { slots, emit }) {
      return () => {
        hooks?.onModalRender?.(props as Record<string, unknown>, emit as (event: string, ...args: unknown[]) => void)
        if (!props.open) return null
        const contentProps = (props.content ?? {}) as Record<string, unknown>
        const ui = (props.ui ?? {}) as Record<string, string>
        return h('div', {
          role: 'dialog',
          ...contentProps,
          'data-open': String(props.open),
          'data-dismissible': String(props.dismissible),
          'data-ui-content': ui.content,
          'data-ui-header': ui.header,
          'data-ui-footer': ui.footer,
          onDismiss: () => emit('update:open', false),
        }, [
          slots.header?.({ close: () => emit('update:open', false) }),
          slots.body?.(),
          slots.footer?.(),
        ])
      }
    },
  }))
}

function textOf(node: HostNode): string {
  return [node.text ?? '', ...node.children.map(textOf)].join('')
}

async function initRouter(startPath = '/tasks/new') {
  router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/tasks', component: { template: '<div/>' } },
      { path: '/tasks/new', component: { template: '<div/>' } },
    ],
  })
  await router.push(startPath)
  await router.isReady()
}

afterEach(() => {
  for (const app of mountedApps.splice(0)) app.unmount()
  modalCount.value = 0
  vi.unstubAllGlobals()
})

describe('SharedActionModal', () => {
  describe('route-backed mode', () => {
    it('registers as an open action modal from mount to unmount and renders h1 with aria-labelledby/describedby', async () => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks/new')

      const ActionModal = loadActionModal()
      const app = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, {
          title: 'مهمة جديدة',
          description: 'تُضاف إلى المشروع',
          backTo: '/tasks',
        }),
      }))
      registerUiStubs(app)
      const host = createHostNode()
      app.mount(host)

      expect(modalCount.value).toBe(1)

      const dialog = findNode(host, node => node.props['data-testid'] === 'action-modal')
      const heading = findNode(host, node => node.type === 'h1')
      const description = findNode(host, node => node.type === 'p')
      expect(dialog).toBeTruthy()
      expect(heading).toBeTruthy()
      expect(textOf(heading!)).toContain('مهمة جديدة')
      expect(dialog!.props['aria-labelledby']).toBe(heading!.props.id)
      expect(description?.props.id).toBeTruthy()
      expect(dialog!.props['aria-describedby']).toBe(description!.props.id)

      app.unmount()
      expect(modalCount.value).toBe(0)
    })

    it('navigates to backTo when dismissed and keeps open when a route guard blocks departure', async () => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks/new')
      let allow = false
      let settled = false
      router.beforeEach(() => allow)
      router.afterEach(() => { settled = true })

      const ActionModal = loadActionModal()
      let primaryDismiss: (() => void) | undefined
      let latestOpen = true
      const app = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, { title: 'مهمة جديدة', backTo: '/tasks' }),
      }))
      registerUiStubs(app, {
        onModalRender(props, emit) {
          latestOpen = Boolean(props.open)
          primaryDismiss = () => emit('update:open', false)
        },
      })
      const host = createHostNode()
      app.mount(host)
      mountedApps.push(app)

      primaryDismiss!()
      await vi.waitFor(() => expect(settled).toBe(true))
      await Vue.nextTick()
      expect(router.currentRoute.value.path).toBe('/tasks/new')
      expect(latestOpen).toBe(true)

      settled = false
      allow = true
      primaryDismiss!()
      await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/tasks'))
      await Vue.nextTick()
      expect(latestOpen).toBe(false)
    })
  })

  describe('state-backed mode', () => {
    it('renders h2, does not register heading demotion, and opens unsaved discard confirmation when dirty', async () => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks')

      const ActionModal = loadActionModal()
      const open = Vue.ref(true)
      const cancelled = vi.fn()
      const app = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, {
          title: 'إعداد سريع',
          open: open.value,
          dirty: true,
          'onUpdate:open': (val: boolean) => { open.value = val },
          onCancel: cancelled,
        }),
      }))
      registerUiStubs(app)
      const host = createHostNode()
      app.mount(host)
      mountedApps.push(app)

      expect(modalCount.value).toBe(0)
      expect(findNode(host, node => node.type === 'h1')).toBeUndefined()
      const heading = findNode(host, node => node.type === 'h2')
      expect(heading).toBeTruthy()
      expect(textOf(heading!)).toContain('إعداد سريع')

      const dialog = findNode(host, node => node.props['data-testid'] === 'action-modal')!
      ;(dialog.props.onDismiss as () => void)()
      await Vue.nextTick()

      // Main modal stays open and discard dialog opens instead.
      expect(open.value).toBe(true)
      expect(cancelled).not.toHaveBeenCalled()
      const confirmDialog = findNode(host, node => node.props['data-testid'] === 'action-modal-unsaved-dialog')
      expect(confirmDialog).toBeTruthy()

      // Staying dismisses only the confirmation dialog.
      const stayButton = findNode(host, node => node.props['data-testid'] === 'action-modal-discard-stay')!
      ;(stayButton.props.onClick as () => void)()
      await Vue.nextTick()
      expect(open.value).toBe(true)
      expect(findNode(host, node => node.props['data-testid'] === 'action-modal-unsaved-dialog')).toBeUndefined()

      // Dismissing again and confirming closes the modal and emits cancel.
      ;(dialog.props.onDismiss as () => void)()
      await Vue.nextTick()
      const discardButton = findNode(host, node => node.props['data-testid'] === 'action-modal-discard-confirm')!
      ;(discardButton.props.onClick as () => void)()
      await Vue.nextTick()
      expect(open.value).toBe(false)
      expect(cancelled).toHaveBeenCalledTimes(1)
    })

    it('closes immediately when not dirty', async () => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks')

      const ActionModal = loadActionModal()
      const open = Vue.ref(true)
      const cancelled = vi.fn()
      const app = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, {
          title: 'إعداد',
          open: open.value,
          dirty: false,
          'onUpdate:open': (val: boolean) => { open.value = val },
          onCancel: cancelled,
        }),
      }))
      registerUiStubs(app)
      const host = createHostNode()
      app.mount(host)
      mountedApps.push(app)

      const dialog = findNode(host, node => node.props['data-testid'] === 'action-modal')!
      ;(dialog.props.onDismiss as () => void)()
      await Vue.nextTick()
      expect(open.value).toBe(false)
      expect(cancelled).toHaveBeenCalledTimes(1)
    })
  })

  describe('sizes and step layouts', () => {
    it.each(['md', 'lg', 'xl'] as const)('applies semantic width class for size=%s', async (size) => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks/new')

      const ActionModal = loadActionModal()
      const app = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, { title: 'Test', backTo: '/tasks', size }),
      }))
      registerUiStubs(app)
      const host = createHostNode()
      app.mount(host)
      mountedApps.push(app)

      const dialog = findNode(host, node => node.props['data-testid'] === 'action-modal')!
      expect(dialog.props['data-ui-content']).toContain(`liwan-action-modal--${size}`)
    })

    it('renders no stepper chrome when steps are omitted or have <= 1 item', async () => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks/new')

      const ActionModal = loadActionModal()
      const app = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, {
          title: 'Single step',
          backTo: '/tasks',
          steps: [{ id: 'only', title: 'Only' }],
        }),
      }))
      registerUiStubs(app)
      const host = createHostNode()
      app.mount(host)
      mountedApps.push(app)

      expect(findNode(host, node => node.props['data-slot'] === 'action-modal-top-stepper')).toBeUndefined()
      expect(findNode(host, node => node.props['data-slot'] === 'action-modal-rail')).toBeUndefined()
      expect(findNode(host, node => node.props['data-slot'] === 'action-modal-mobile-stepper')).toBeUndefined()
    })

    it('renders the top horizontal stepper for 2-4 steps in auto layout', async () => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks/new')

      const ActionModal = loadActionModal()
      const steps: ActionStep[] = [
        { id: 's1', title: 'Step 1' },
        { id: 's2', title: 'Step 2' },
        { id: 's3', title: 'Step 3' },
      ]
      const app = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, { title: 'Multi', backTo: '/tasks', steps }),
      }))
      registerUiStubs(app)
      const host = createHostNode()
      app.mount(host)
      mountedApps.push(app)

      expect(findNode(host, node => node.props['data-slot'] === 'action-modal-top-stepper')).toBeTruthy()
      expect(findNode(host, node => node.props['data-testid'] === 'u-stepper')).toBeTruthy()
      expect(findNode(host, node => node.props['data-slot'] === 'action-modal-mobile-stepper')).toBeTruthy()
      expect(findNode(host, node => node.props['data-slot'] === 'action-modal-rail')).toBeUndefined()
    })

    it('renders the start-side vertical rail for 5+ steps in auto layout', async () => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks/new')

      const ActionModal = loadActionModal()
      const steps: ActionStep[] = [
        { id: 's1', title: 'Step 1' },
        { id: 's2', title: 'Step 2' },
        { id: 's3', title: 'Step 3' },
        { id: 's4', title: 'Step 4' },
        { id: 's5', title: 'Step 5', optional: true },
      ]
      const app = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, { title: 'Wizard', backTo: '/tasks', steps }),
      }))
      registerUiStubs(app)
      const host = createHostNode()
      app.mount(host)
      mountedApps.push(app)

      expect(findNode(host, node => node.props['data-slot'] === 'action-modal-rail')).toBeTruthy()
      expect(findNode(host, node => node.props['data-slot'] === 'action-modal-rail-progress')).toBeTruthy()
      expect(findNode(host, node => node.props['data-slot'] === 'action-modal-top-stepper')).toBeUndefined()
      const railButtons = findNodes(host, node => typeof node.props['data-step-id'] === 'string')
      expect(railButtons).toHaveLength(5)
      expect(railButtons[0]!.props['aria-current']).toBe('step')
      expect(railButtons[1]!.props.disabled).toBe(true)
    })
  })

  describe('managedFooter navigation, validation, skip, and submit', () => {
    it('drives step navigation, runs async validation before advancing and submitting, and supports skip', async () => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks/new')

      let step1Valid = false
      let step3Valid = false
      const validateStep1 = vi.fn(async () => step1Valid)
      const validateStep3 = vi.fn(async () => step3Valid)
      const onSubmit = vi.fn()
      const onSkip = vi.fn()
      const onStepChange = vi.fn()

      const steps: ActionStep[] = [
        { id: 'info', title: 'Info', validate: validateStep1 },
        { id: 'extras', title: 'Extras', optional: true },
        { id: 'confirm', title: 'Confirm', validate: validateStep3 },
      ]

      const ActionModal = loadActionModal()
      const app = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, {
          title: 'Create Employee',
          backTo: '/tasks',
          steps,
          allowSkip: true,
          managedFooter: true,
          onSubmit,
          onSkip,
          onStepChange,
        }, {
          'step-info': () => h('div', { 'data-testid': 'body-info' }, 'Info form'),
          'step-extras': () => h('div', { 'data-testid': 'body-extras' }, 'Extras form'),
          'step-confirm': () => h('div', { 'data-testid': 'body-confirm' }, 'Confirm form'),
        }),
      }))
      registerUiStubs(app)
      const host = createHostNode()
      app.mount(host)
      mountedApps.push(app)

      expect(findNode(host, node => node.props['data-testid'] === 'body-info')).toBeTruthy()
      expect(findNode(host, node => node.props['data-testid'] === 'action-modal-prev')).toBeUndefined()

      // Next fails while step 1 validation returns false.
      const nextBtn = findNode(host, node => node.props['data-testid'] === 'action-modal-next')!
      await (nextBtn.props.onClick as () => Promise<void>)()
      await Vue.nextTick()
      expect(validateStep1).toHaveBeenCalledTimes(1)
      expect(findNode(host, node => node.props['data-testid'] === 'body-info')).toBeTruthy()

      // Step 1 passes -> advances to optional step 2.
      step1Valid = true
      await (nextBtn.props.onClick as () => Promise<void>)()
      await Vue.nextTick()
      expect(findNode(host, node => node.props['data-testid'] === 'body-extras')).toBeTruthy()
      expect(onStepChange).toHaveBeenLastCalledWith('extras', 1)

      // Skip optional step 2 -> advances to step 3 and emits skip.
      const skipBtn = findNode(host, node => node.props['data-testid'] === 'action-modal-skip')!
      expect(skipBtn).toBeTruthy()
      ;(skipBtn.props.onClick as () => void)()
      await Vue.nextTick()
      expect(onSkip).toHaveBeenCalledWith('extras')
      expect(findNode(host, node => node.props['data-testid'] === 'body-confirm')).toBeTruthy()

      // Final submit validates step 3 first: fails -> no submit event.
      const submitBtn = findNode(host, node => node.props['data-testid'] === 'action-modal-submit')!
      await (submitBtn.props.onClick as () => Promise<void>)()
      await Vue.nextTick()
      expect(validateStep3).toHaveBeenCalledTimes(1)
      expect(onSubmit).not.toHaveBeenCalled()

      // Step 3 passes -> emits submit.
      step3Valid = true
      await (submitBtn.props.onClick as () => Promise<void>)()
      await Vue.nextTick()
      expect(onSubmit).toHaveBeenCalledTimes(1)

      // Previous moves back to step 2.
      const prevBtn = findNode(host, node => node.props['data-testid'] === 'action-modal-prev')!
      ;(prevBtn.props.onClick as () => void)()
      await Vue.nextTick()
      expect(findNode(host, node => node.props['data-testid'] === 'body-extras')).toBeTruthy()
    })

    it('handles async validate() rejections cleanly on Next and Submit without unhandled rejections', async () => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks/new')
      const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined)

      let failStep1 = true
      let failStep2 = true
      const onSubmit = vi.fn()
      const steps: ActionStep[] = [
        {
          id: 's1',
          title: 'Step 1',
          validate: async () => {
            if (failStep1) throw new Error('step 1 boom')
            return true
          },
        },
        {
          id: 's2',
          title: 'Step 2',
          validate: async () => {
            if (failStep2) throw new Error('step 2 boom')
            return true
          },
        },
      ]

      const ActionModal = loadActionModal()
      const app = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, {
          title: 'Reject safety',
          backTo: '/tasks',
          steps,
          managedFooter: true,
          onSubmit,
        }, {
          'step-s1': () => h('div', { 'data-testid': 'body-s1' }),
          'step-s2': () => h('div', { 'data-testid': 'body-s2' }),
        }),
      }))
      registerUiStubs(app)
      const host = createHostNode()
      app.mount(host)
      mountedApps.push(app)

      // Next rejects -> settles cleanly, stays on s1, marks s1 error.
      const nextBtn = findNode(host, node => node.props['data-testid'] === 'action-modal-next')!
      await expect((nextBtn.props.onClick as () => Promise<unknown>)()).resolves.toBe(false)
      await Vue.nextTick()
      expect(findNode(host, node => node.props['data-testid'] === 'body-s1')).toBeTruthy()
      const s1StepperBtn = findNode(host, node => node.props['data-stepper-item'] === 's1')!
      expect(s1StepperBtn.props['data-step-status']).toBe('error')

      // Recover step 1 -> advance to step 2.
      failStep1 = false
      await expect((nextBtn.props.onClick as () => Promise<unknown>)()).resolves.toBe(true)
      await Vue.nextTick()
      expect(findNode(host, node => node.props['data-testid'] === 'body-s2')).toBeTruthy()

      // Submit rejects -> settles cleanly, does not emit submit, marks s2 error.
      const submitBtn = findNode(host, node => node.props['data-testid'] === 'action-modal-submit')!
      await expect((submitBtn.props.onClick as () => Promise<unknown>)()).resolves.toBeUndefined()
      await Vue.nextTick()
      expect(onSubmit).not.toHaveBeenCalled()
      const s2StepperBtn = findNode(host, node => node.props['data-stepper-item'] === 's2')!
      expect(s2StepperBtn.props['data-step-status']).toBe('error')

      // Recover step 2 -> submit succeeds.
      failStep2 = false
      await (submitBtn.props.onClick as () => Promise<void>)()
      await Vue.nextTick()
      expect(onSubmit).toHaveBeenCalledTimes(1)

      errorSpy.mockRestore()
    })

    it('locks stepper, rail, close button, dismissible, and step switching while pending', async () => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks')

      const open = Vue.ref(true)
      const pending = Vue.ref(true)
      const cancelled = vi.fn()
      let emitStepper: ((event: string, ...args: unknown[]) => void) | undefined
      const railSteps: ActionStep[] = [
        { id: 's1', title: 'Step 1' },
        { id: 's2', title: 'Step 2', optional: true },
        { id: 's3', title: 'Step 3' },
        { id: 's4', title: 'Step 4' },
        { id: 's5', title: 'Step 5' },
      ]

      const ActionModal = loadActionModal()
      const modalRef = Vue.ref<{
        next: () => Promise<boolean>
        prev: () => boolean
        skip: () => boolean
        goTo: (id: string) => boolean
      } | null>(null)
      const app = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, {
          ref: modalRef,
          title: 'Busy wizard',
          open: open.value,
          steps: railSteps,
          step: 's2',
          linear: false,
          allowSkip: true,
          managedFooter: true,
          pending: pending.value,
          'onUpdate:open': (val: boolean) => { open.value = val },
          onCancel: cancelled,
        }),
      }))
      registerUiStubs(app)
      const host = createHostNode()
      app.mount(host)
      mountedApps.push(app)

      const dialog = findNode(host, node => node.props['data-testid'] === 'action-modal')!
      expect(dialog.props['data-dismissible']).toBe('false')

      const closeBtn = findNode(host, node => node.props['data-testid'] === 'action-modal-close')!
      expect(closeBtn.props.disabled).toBe(true)

      const railButtons = findNodes(host, node => typeof node.props['data-step-id'] === 'string')
      expect(railButtons.every(btn => btn.props.disabled === true)).toBe(true)

      // Dismiss and imperative navigation all bail while pending.
      ;(dialog.props.onDismiss as () => void)()
      await Vue.nextTick()
      expect(open.value).toBe(true)
      expect(cancelled).not.toHaveBeenCalled()
      expect(await modalRef.value!.next()).toBe(false)
      expect(modalRef.value!.prev()).toBe(false)
      expect(modalRef.value!.skip()).toBe(false)
      expect(modalRef.value!.goTo('s1')).toBe(false)

      // Also verify top-stepper items lock and onStepperSelect bails while pending.
      const topSteps: ActionStep[] = [
        { id: 'a', title: 'A' },
        { id: 'b', title: 'B' },
      ]
      const topApp = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, {
          title: 'Busy top',
          open: true,
          steps: topSteps,
          linear: false,
          pending: true,
        }),
      }))
      registerUiStubs(topApp, {
        onStepperRender(_props, emit) {
          emitStepper = emit
        },
      })
      const topHost = createHostNode()
      topApp.mount(topHost)
      mountedApps.push(topApp)

      const topItems = findNodes(topHost, node => typeof node.props['data-stepper-item'] === 'string')
      expect(topItems.every(btn => btn.props.disabled === true)).toBe(true)
      emitStepper!('update:modelValue', 'b')
      await Vue.nextTick()
      const topStepper = findNode(topHost, node => node.props['data-testid'] === 'u-stepper')!
      expect(topStepper.props['data-model-value']).toBe('a')
    })
  })

  describe('SharedFormActions host compatibility', () => {
    it('provides FORM_ACTIONS_HOST with mounted footerTarget and reveals footer when active > 0', async () => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks/new')

      const ActionModal = loadActionModal()
      let injectedHost: { target: Vue.Ref<HTMLElement | null>; active: Vue.Ref<number> } | null = null

      const FakeFormActions = defineComponent({
        setup() {
          injectedHost = Vue.inject(FORM_ACTIONS_HOST, null)
          return () => h('div', { 'data-testid': 'fake-actions' })
        },
      })

      const app = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, { title: 'Form', backTo: '/tasks' }, {
          default: () => h(FakeFormActions),
        }),
      }))
      registerUiStubs(app)
      const host = createHostNode()
      app.mount(host)
      mountedApps.push(app)

      expect(injectedHost).not.toBeNull()
      expect(injectedHost!.target.value).toBeTruthy()

      const dialogBefore = findNode(host, node => node.props['data-testid'] === 'action-modal')!
      expect(dialogBefore.props['data-ui-footer']).toBe('hidden')

      // Simulating SharedFormActions mounting inside a <form>: incrementing active makes the pinned footer visible.
      injectedHost!.active.value = 1
      await Vue.nextTick()
      const dialogAfter = findNode(host, node => node.props['data-testid'] === 'action-modal')!
      expect(dialogAfter.props['data-ui-footer']).toContain('liwan-action-modal-footer-surface')
    })
  })

  describe('Phase 3 customization props and declarative skipped status', () => {
    it('visually hides header with sr-only when hideHeader is true, omits interactive header chrome, and preserves accessible heading and description links', async () => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks')

      const ActionModal = loadActionModal()
      const hideHeader = Vue.ref(true)
      const steps: ActionStep[] = [
        { id: 's1', title: 'Step 1' },
        { id: 's2', title: 'Step 2' },
      ]
      const app = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, {
          title: 'Welcome Title',
          description: 'Welcome Description',
          icon: 'i-lucide-sparkles',
          steps,
          stepLayout: 'rail',
          open: true,
          hideHeader: hideHeader.value,
        }, {
          'header-extra': () => h('span', { 'data-testid': 'header-extra-badge' }, 'Beta'),
          'header-actions': () => h('button', { type: 'button', 'data-testid': 'header-custom-action' }, 'Help'),
        }),
      }))
      registerUiStubs(app)
      const host = createHostNode()
      app.mount(host)
      mountedApps.push(app)

      const dialog = findNode(host, node => node.props['data-testid'] === 'action-modal')!
      const heading = findNode(host, node => node.type === 'h2')!
      const description = findNode(host, node => node.type === 'p')!
      expect(dialog.props['data-ui-header']).toBe('sr-only p-0 border-0 min-h-0')
      expect(dialog.props['aria-labelledby']).toBe(heading.props.id)
      expect(dialog.props['aria-describedby']).toBe(description.props.id)
      // Non-heading chrome is omitted from the sr-only header.
      expect(findNode(host, node => node.props['data-slot'] === 'action-modal-icon')).toBeUndefined()
      expect(findNode(host, node => node.props['data-testid'] === 'header-extra-badge')).toBeUndefined()
      expect(findNode(host, node => node.props['data-slot'] === 'action-modal-rail-progress')).toBeUndefined()
      expect(findNode(host, node => node.props['data-testid'] === 'header-custom-action')).toBeUndefined()
      expect(findNode(host, node => node.props['data-testid'] === 'action-modal-close')).toBeUndefined()

      hideHeader.value = false
      await Vue.nextTick()
      const dialogVisible = findNode(host, node => node.props['data-testid'] === 'action-modal')!
      expect(dialogVisible.props['data-ui-header']).toBe('shrink-0 border-b border-default px-4 py-3.5 sm:px-6 min-h-0')
      expect(findNode(host, node => node.props['data-slot'] === 'action-modal-icon')).toBeTruthy()
      expect(findNode(host, node => node.props['data-testid'] === 'header-extra-badge')).toBeTruthy()
      expect(findNode(host, node => node.props['data-slot'] === 'action-modal-rail-progress')).toBeTruthy()
      expect(findNode(host, node => node.props['data-testid'] === 'header-custom-action')).toBeTruthy()
      expect(findNode(host, node => node.props['data-testid'] === 'action-modal-close')).toBeTruthy()
    })

    it('overrides progress (clamped 0..100), progressLabel, progressText, progressTestId, railTestId, step.testId, and closeTestId', async () => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks')

      const steps: ActionStep[] = [
        { id: 's1', title: 'Step 1', testId: 'custom-step-1' },
        { id: 's2', title: 'Step 2', testId: 'custom-step-2' },
        { id: 's3', title: 'Step 3' },
      ]
      const progress = Vue.ref<number | undefined>(142.4)

      const ActionModal = loadActionModal()
      const app = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, {
          title: 'Custom Wizard',
          open: true,
          steps,
          stepLayout: 'rail',
          linear: false,
          progress: progress.value,
          progressLabel: 'Overall completion',
          progressText: '75% done',
          progressTestId: 'wizard-progress-text',
          railTestId: 'wizard-rail',
          closeTestId: 'wizard-close',
        }),
      }))
      registerUiStubs(app)
      const host = createHostNode()
      app.mount(host)
      mountedApps.push(app)

      const rail = findNode(host, node => node.props['data-slot'] === 'action-modal-rail')!
      expect(rail.props['data-testid']).toBe('wizard-rail')

      const step1Btn = findNode(host, node => node.props['data-step-id'] === 's1')!
      const step2Btn = findNode(host, node => node.props['data-step-id'] === 's2')!
      const step3Btn = findNode(host, node => node.props['data-step-id'] === 's3')!
      expect(step1Btn.props['data-testid']).toBe('custom-step-1')
      expect(step2Btn.props['data-testid']).toBe('custom-step-2')
      expect(step3Btn.props['data-testid']).toBeUndefined()

      expect(findNode(host, node => node.props['data-testid'] === 'wizard-close')).toBeTruthy()
      expect(findNode(host, node => node.props['data-testid'] === 'action-modal-close')).toBeUndefined()

      const progressTextNode = findNode(host, node => node.props['data-testid'] === 'wizard-progress-text')!
      expect(textOf(progressTextNode).trim()).toBe('75% done')

      // Clamps > 100 to 100 on both rail and mobile SharedProgress bars.
      const progressBarsHigh = findNodes(host, node => node.props['data-slot'] === 'progress')
      expect(progressBarsHigh).toHaveLength(2)
      expect(progressBarsHigh.every(bar => bar.props['data-value'] === 100)).toBe(true)
      expect(progressBarsHigh.every(bar => bar.props['aria-label'] === 'Overall completion')).toBe(true)

      // Clamps < 0 to 0.
      progress.value = -15
      await Vue.nextTick()
      const progressBarsLow = findNodes(host, node => node.props['data-slot'] === 'progress')
      expect(progressBarsLow.every(bar => bar.props['data-value'] === 0)).toBe(true)

      // Rounds fractional values.
      progress.value = 66.6
      await Vue.nextTick()
      const progressBarsMid = findNodes(host, node => node.props['data-slot'] === 'progress')
      expect(progressBarsMid.every(bar => bar.props['data-value'] === 67)).toBe(true)
    })

    it('renders #header-actions slot right before the close button with slotContext', async () => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks')

      const ActionModal = loadActionModal()
      const steps: ActionStep[] = [
        { id: 's1', title: 'Step 1' },
        { id: 's2', title: 'Step 2' },
      ]
      let capturedStep: string | undefined
      const app = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, {
          title: 'With Actions',
          open: true,
          steps,
          closeTestId: 'custom-close',
        }, {
          'header-actions': (ctx: { step: string }) => {
            capturedStep = ctx.step
            return h('button', { type: 'button', 'data-testid': 'header-extra-action' }, 'Help')
          },
        }),
      }))
      registerUiStubs(app)
      const host = createHostNode()
      app.mount(host)
      mountedApps.push(app)

      expect(capturedStep).toBe('s1')
      const actionBtn = findNode(host, node => node.props['data-testid'] === 'header-extra-action')
      const closeBtn = findNode(host, node => node.props['data-testid'] === 'custom-close')
      expect(actionBtn).toBeTruthy()
      expect(closeBtn).toBeTruthy()

      const headerContainer = findNode(
        host,
        node => node.children.includes(actionBtn!) && node.children.includes(closeBtn!),
      )!
      expect(headerContainer).toBeTruthy()
      expect(headerContainer.children.indexOf(actionBtn!)).toBeLessThan(headerContainer.children.indexOf(closeBtn!))
    })

    it('renders muted i-lucide-minus badge for externally supplied status="skipped" in both rail and top layouts', async () => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks')

      const steps: ActionStep[] = [
        { id: 's1', title: 'Done', status: 'complete' },
        { id: 's2', title: 'Skipped', status: 'skipped' },
        { id: 's3', title: 'Active', status: 'current' },
      ]

      const ActionModal = loadActionModal()

      // Rail layout
      const railApp = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, {
          title: 'Rail Skipped',
          open: true,
          steps,
          step: 's3',
          stepLayout: 'rail',
          linear: false,
        }),
      }))
      registerUiStubs(railApp)
      const railHost = createHostNode()
      railApp.mount(railHost)
      mountedApps.push(railApp)

      const skippedRailBtn = findNode(railHost, node => node.props['data-step-id'] === 's2')!
      expect(skippedRailBtn.props['data-step-status']).toBe('skipped')
      const skippedBadge = findNode(skippedRailBtn, node => node.props['data-slot'] === 'step-badge')!
      expect(skippedBadge.props['data-status']).toBe('skipped')
      expect(String(skippedBadge.props.class)).toContain('bg-muted text-muted')
      const minusIcon = findNode(skippedBadge, node => node.props['data-icon'] === 'i-lucide-minus')
      expect(minusIcon).toBeTruthy()

      // Top stepper layout
      let capturedItems: Array<Record<string, unknown>> = []
      const topApp = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, {
          title: 'Top Skipped',
          open: true,
          steps,
          step: 's3',
          stepLayout: 'top',
          linear: false,
        }),
      }))
      registerUiStubs(topApp, {
        onStepperRender(props) {
          capturedItems = (props.items ?? []) as Array<Record<string, unknown>>
        },
      })
      const topHost = createHostNode()
      topApp.mount(topHost)
      mountedApps.push(topApp)

      const skippedItem = capturedItems.find(item => item.value === 's2')!
      expect(skippedItem.skipped).toBe(true)
      expect((skippedItem.ui as { trigger?: string })?.trigger).toContain('bg-muted text-muted')
      const skippedStepperBtn = findNode(topHost, node => node.props['data-stepper-item'] === 's2')!
      expect(findNode(skippedStepperBtn, node => node.props['data-icon'] === 'i-lucide-minus')).toBeTruthy()
    })

    it('syncs controlled step when steps populate dynamically without emitting update:step back to step 0', async () => {
      vi.stubGlobal('useState', () => modalCount)
      await initRouter('/tasks')

      const ActionModal = loadActionModal()
      const steps = Vue.ref<ActionStep[] | undefined>(undefined)
      const controlledStep = Vue.ref<string | undefined>(undefined)
      const onUpdateStep = vi.fn()
      const modalRef = Vue.ref<{ activeStep: string; activeIndex: number } | null>(null)

      const app = hostRenderer.createApp(defineComponent({
        render: () => h(ActionModal, {
          ref: modalRef,
          title: 'Dynamic Steps',
          open: true,
          steps: steps.value,
          step: controlledStep.value,
          stepLayout: 'rail',
          'onUpdate:step': onUpdateStep,
        }),
      }))
      registerUiStubs(app)
      const host = createHostNode()
      app.mount(host)
      mountedApps.push(app)

      // Set controlled step before steps arrive (e.g. async state loads step id before step definitions).
      controlledStep.value = 's2'
      await Vue.nextTick()

      // Populate steps from undefined -> array while controlled step is already 's2'.
      steps.value = [
        { id: 's1', title: 'Step 1' },
        { id: 's2', title: 'Step 2' },
        { id: 's3', title: 'Step 3' },
      ]
      await Vue.nextTick()

      expect(modalRef.value!.activeStep).toBe('s2')
      expect(modalRef.value!.activeIndex).toBe(1)
      expect(onUpdateStep).not.toHaveBeenCalled()
      const step2Btn = findNode(host, node => node.props['data-step-id'] === 's2')!
      expect(step2Btn.props['aria-current']).toBe('step')

      // Clear back to [] and repopulate while step is set to 's3'.
      steps.value = []
      await Vue.nextTick()
      controlledStep.value = 's3'
      await Vue.nextTick()
      steps.value = [
        { id: 's1', title: 'Step 1' },
        { id: 's2', title: 'Step 2' },
        { id: 's3', title: 'Step 3' },
      ]
      await Vue.nextTick()

      expect(modalRef.value!.activeStep).toBe('s3')
      expect(modalRef.value!.activeIndex).toBe(2)
      expect(onUpdateStep).not.toHaveBeenCalled()
    })
  })
})
