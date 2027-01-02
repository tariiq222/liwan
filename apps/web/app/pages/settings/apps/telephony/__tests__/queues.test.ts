import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as contracts from '@liwan/contracts'
import type { TelephonyQueueWrite, TelephonySettings, TelephonySettingsOptions } from '@liwan/contracts'
import ts from 'typescript'
import { createI18n } from 'vue-i18n'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import arTelephony from '../../../../../../i18n/locales/ar/telephony.json'
import enTelephony from '../../../../../../i18n/locales/en/telephony.json'
import { visibleSettingsPages } from '../../../../../composables/nav/shellModules'
import { useSettingsForm } from '../../../../../composables/settings/useSettingsForm'
import * as destinationDraft from '../../../../../composables/telephony/destinationDraft'
import * as linePresentation from '../../../../../composables/telephony/linePresentation'
import { ApiError } from '../../../../../composables/useApi'
import { canReachPath } from '../../../../../utils/accessPolicy'

/*
 * The queue surface of the telephony settings: hidden without the `telephony.queues` feature, a new queue starting
 * from the tenant's and the declared defaults, and the queue settings card saving only its own eight fields. The
 * components run from their real SFCs into host nodes; every other component is a stand-in that passes its attributes
 * through.
 */
type HostNode = { type: string; children: HostNode[]; parent: HostNode | null; props: Record<string, any>; style: Record<string, string>; text: string }
const node = (type = 'root', text = ''): HostNode => ({ type, text, children: [], parent: null, props: {}, style: {} })
const renderer = Vue.createRenderer<HostNode, HostNode>({
  patchProp: (el, key, _old, value) => { el.props[key] = value },
  insert(child, parent, anchor) {
    if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1)
    child.parent = parent
    const index = anchor ? parent.children.indexOf(anchor) : -1
    parent.children.splice(index < 0 ? parent.children.length : index, 0, child)
  },
  remove(child) {
    if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1)
    child.parent = null
  },
  createElement: type => node(type), createText: text => node('text', text), createComment: () => node('comment', ''),
  setText: (el, text) => { el.text = text }, setElementText: (el, text) => { el.text = text; el.children = [] },
  parentNode: el => el.parent, nextSibling: el => el.parent?.children[el.parent.children.indexOf(el) + 1] ?? null,
})
const all = (root: HostNode): HostNode[] => [root, ...root.children.flatMap(all)]
const byTestId = (root: HostNode, id: string) => all(root).find(el => el.props['data-testid'] === id)!

const COMPILER = { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true } }
const source = (path: string) => readFileSync(new URL(`../../../../../${path}`, import.meta.url).pathname, 'utf8')
const compileSfc = (name: string) => ts.transpileModule(
  compileScript(parse(source(`components/telephony/${name}.vue`), { filename: `${name}.vue` }).descriptor, { id: name, inlineTemplate: true }).content,
  COMPILER,
).outputText

const SETTINGS: TelephonySettings = {
  recordingPolicy: 'always',
  recordingAnnouncement: true,
  recordingRetentionDays: 90,
  queueDefaultStrategy: 'round_robin',
  queueRingSeconds: 20,
  queueWrapUpSeconds: 10,
  queueDefaultMaxWaitingCallers: 7,
  queueDefaultHoldMusic: 'ringback',
  abandonedThresholdSeconds: 5,
  agentStatusPolicy: 'both',
  agentAutoUnavailableMissedCalls: 3,
  reportHandleTimeMode: 'talk_plus_wrap_up',
  reportExportPolicy: 'manager',
  monitorAgentNotice: 'none',
}
const OPTIONS: TelephonySettingsOptions = {
  enums: {
    strategy: ['ring_all', 'longest_idle', 'round_robin', 'sequential', 'random', 'fewest_calls'],
    holdMusic: ['default', 'ringback', 'silence'],
    agentStatusPolicy: ['agent', 'supervisor', 'both'],
    recording: ['policy', 'never'],
    destinationType: ['extension', 'queue', 'announcement', 'external', 'hangup'],
    announcement: ['unavailable', 'try_later', 'closed'],
    reportHandleTimeMode: ['talk', 'talk_plus_wrap_up'],
    reportExportPolicy: ['manager', 'supervisor'],
    monitorAgentNotice: ['none', 'indicator'],
  },
  defaults: { maxWaitSeconds: 600 },
  ranges: { queueRingSeconds: [5, 120] },
}
const EXTENSIONS = {
  items: [
    { id: 10, number: '1001', user: { id: 7, name: 'أحمد' }, active: true },
    { id: 11, number: '1002', user: null, active: true },
  ],
  total: 2,
}

function fakeVueQuery() {
  const entries = new Map<string, { data: Vue.Ref<unknown> }>()
  const useQuery = (options: { queryKey: unknown; queryFn: (context: { signal: undefined }) => Promise<unknown> }) => {
    const entry = { data: Vue.ref<unknown>(undefined), error: Vue.ref<unknown>(null), isLoading: Vue.ref(true), isPending: Vue.ref(true) }
    entries.set(JSON.stringify(options.queryKey), entry)
    const run = async () => { entry.data.value = await options.queryFn({ signal: undefined }) }
    void run()
    return { ...entry, refetch: async () => { await run(); return { isError: false, data: entry.data.value } } }
  }
  return {
    useQuery,
    useQueryClient: () => ({
      getQueryData: (key: unknown) => entries.get(JSON.stringify(key))?.data.value,
      setQueryData: (key: unknown, next: unknown) => {
        const entry = entries.get(JSON.stringify(key))
        if (entry) entry.data.value = next
      },
    }),
  }
}

const passThrough = (tag: string) => Vue.defineComponent({
  inheritAttrs: false,
  setup(_props, { attrs, slots }) { return () => Vue.h(tag, attrs, slots.default?.()) },
})

function mount(name: string, plainProps: Record<string, unknown>, $api: ReturnType<typeof vi.fn>, locale?: 'ar' | 'en', supportLocked = false) {
  const props = Vue.reactive(plainProps)
  const componentRef = Vue.ref<Record<string, any> | null>(null)
  const query = fakeVueQuery()
  const i18n = createI18n({ legacy: false, locale: locale ?? 'en', messages: { ar: arTelephony, en: enTelephony } })
  const globals = {
    ref: Vue.ref, reactive: Vue.reactive, computed: Vue.computed, watch: Vue.watch,
    useI18n: () => ({ t: (key: string) => locale && key.startsWith('telephony.') ? i18n.global.t(key) : key }), useHydrated: () => Vue.ref(true), useApi: () => ({ $api }),
  }
  vi.stubGlobal('useI18n', globals.useI18n)
  const modules: Record<string, unknown> = {
    'vue': Vue,
    '@tanstack/vue-query': query,
    '@liwan/contracts': contracts,
    './linePresentation': linePresentation,
    '@/composables/useApi': { ApiError },
    '@/composables/settings/useSettingsForm': { useSettingsForm },
    '@/composables/settings/useApprovalSettingsLock': { useApprovalSettingsLock: () => ({ locked: Vue.ref(supportLocked), reason: Vue.ref(undefined) }) },
    '@/composables/telephony/destinationDraft': destinationDraft,
  }
  const evaluate = (code: string) => {
    const exports: { default?: Vue.Component } = {}
    const require = (specifier: string) => {
      if (specifier in modules) return modules[specifier]
      throw new Error(`${name} imports ${specifier}; declare it in modules`)
    }
    new Function('require', 'exports', ...Object.keys(globals), code)(require, exports, ...Object.values(globals))
    return exports
  }
  modules['@/composables/telephony/queuePresentation'] = evaluate(ts.transpileModule(source('composables/telephony/queuePresentation.ts'), COMPILER).outputText)
  modules['./TelephonyDestinationField.vue'] = evaluate(compileSfc('TelephonyDestinationField')).default
  const component = evaluate(compileSfc(name)).default!

  const app = renderer.createApp({ render: () => Vue.h(component, { ...props, ref: componentRef }) })
  const errors: unknown[] = []
  app.config.errorHandler = (error: unknown) => { errors.push(error) }
  app.component('SharedSettingsCard', Vue.defineComponent({
    props: ['onSave', 'message'],
    setup(card, { slots }) {
      return () => Vue.h('div', { 'data-testid': 'card', 'data-message': card.message }, [
        Vue.h('button', { 'data-testid': 'save', onClick: () => card.onSave?.() }), slots.default?.(),
      ])
    },
  }))
  for (const tag of ['SharedPageState', 'SharedUnsavedChanges', 'SharedFormSection', 'SharedFormActions', 'SharedSettingRow', 'UFormField', 'UAlert']) {
    app.component(tag, passThrough('div'))
  }
  for (const tag of ['SharedOptionCards', 'UInput', 'UInputNumber', 'USelect', 'USwitch', 'UButton']) app.component(tag, passThrough('input'))
  const root = node()
  app.mount(root)
  const settle = async () => {
    for (let round = 0; round < 4; round++) { await new Promise(resolve => setTimeout(resolve)); await Vue.nextTick() }
    expect(errors).toEqual([])
  }
  const update = async (testId: string, value: unknown) => {
    byTestId(root, testId).props['onUpdate:modelValue'](value)
    await Vue.nextTick()
  }
  return { app, root, props, componentRef, settle, update }
}

describe('the telephony queue surface without the queues feature', () => {
  const identity = (features: string[]) => ({
    capabilities: ['telephony.use', 'telephony.manage'],
    is_root_company: true,
    platform: { readable_features: features, writable_features: features },
  })
  const parts = (features: string[]) => visibleSettingsPages(identity(features))
    .find(({ page }) => page.id === 'telephony')!.parts.map(part => part.id)

  it('lists the queue parts and opens the queue pages only with telephony.queues', () => {
    expect(parts(['telephony.enabled'])).toEqual(['lines', 'extensions', 'recording'])
    expect(parts(['telephony.enabled', 'telephony.queues'])).toEqual(['lines', 'extensions', 'recording', 'queues', 'queueSettings', 'breakReasons'])
    for (const path of ['/settings/apps/telephony/queues/new', '/settings/apps/telephony/queues/8/edit']) {
      expect(canReachPath(identity(['telephony.enabled']), path)).toBe(false)
      expect(canReachPath(identity(['telephony.enabled', 'telephony.queues']), path)).toBe(true)
    }
  })
})

describe('the telephony queue strategies', () => {
  it.each(['ar', 'en'] as const)('offers six translated choices and preserves selection in %s', async (locale) => {
    for (const name of ['TelephonyQueueForm', 'TelephonyQueueSettingsCard']) {
      const $api = vi.fn(async (path: string) => {
        if (path === '/api/v1/telephony/settings') return SETTINGS
        if (path === '/api/v1/telephony/settings/options') return OPTIONS
        if (path === '/api/v1/telephony/extensions') return EXTENSIONS
        return { items: [], total: 0 }
      })
      const screen = mount(name, { backTo: '/settings/apps/telephony#queues', id: 'queueSettings', canEdit: true }, $api, locale)
      await screen.settle()
      const choice = byTestId(screen.root, name === 'TelephonyQueueForm' ? 'telephony-queue-strategy' : 'telephony-queue-default-strategy')
      expect(choice.props['model-value']).toBe('round_robin')
      expect(choice.props.options.map((option: { value: string }) => option.value)).toEqual(['ring_all', 'longest_idle', 'round_robin', 'sequential', 'random', 'fewest_calls'])
      for (const option of choice.props.options) {
        expect(option.label).toBeTruthy()
        expect(option.description).toBeTruthy()
        expect(option.label).not.toContain('telephony.')
        expect(option.description).not.toContain('telephony.')
      }
      await screen.update(name === 'TelephonyQueueForm' ? 'telephony-queue-strategy' : 'telephony-queue-default-strategy', 'fewest_calls')
      expect(choice.props['model-value']).toBe('fewest_calls')
      screen.app.unmount()
    }
  })
})

describe('the telephony queue form', () => {
  it('uses one announcement interval for position and measured wait estimates and saves the choice', async () => {
    const $api = vi.fn(async (path: string, options: { method?: string; body?: TelephonyQueueWrite }) => {
      if (options.method === 'POST') return { ...options.body, id: 8, companyId: 1, members: [], noAnswerDestination: { type: 'hangup', extension: null, queue: null, announcement: null, number: null } }
      if (path === '/api/v1/telephony/settings') return SETTINGS
      if (path === '/api/v1/telephony/settings/options') return OPTIONS
      if (path === '/api/v1/telephony/extensions') return EXTENSIONS
      return { items: [], total: 0 }
    })
    const screen = mount('TelephonyQueueForm', { backTo: '/settings/apps/telephony#queues' }, $api)
    await screen.settle()
    expect(byTestId(screen.root, 'telephony-queue-wait-time').props.modelValue).toBe(false)
    expect(byTestId(screen.root, 'telephony-queue-position-seconds')).toBeUndefined()
    await screen.update('telephony-queue-wait-time', true)
    expect(byTestId(screen.root, 'telephony-queue-position-seconds')).toBeDefined()
    expect(byTestId(screen.root, 'telephony-queue-wait-time-help')).toBeDefined()
    await screen.update('telephony-queue-position', true)
    await screen.update('telephony-queue-wait-time', false)
    expect(byTestId(screen.root, 'telephony-queue-position-seconds')).toBeDefined()
    await screen.update('telephony-queue-wait-time', true)
    await screen.update('telephony-queue-position-seconds', 60)
    await screen.update('telephony-queue-name', 'Support')
    await screen.update('telephony-queue-number', '6000')
    byTestId(screen.root, 'telephony-queue-form').props.onSubmit({ preventDefault: vi.fn() })
    await screen.settle()
    expect($api.mock.calls.find(call => call[1]?.method === 'POST')![1].body).toMatchObject({ waitTimeAnnouncement: true, positionAnnouncement: true, positionAnnouncementSeconds: 60, callbackEnabled: false })
    screen.app.unmount()
  })

  it('requires consent audio then saves callback for the original caller only', async () => {
    const $api = vi.fn(async (path: string, options: { method?: string; body?: TelephonyQueueWrite }) => {
      if (options.method === 'POST') return { ...options.body, id: 8, companyId: 1, members: [], noAnswerDestination: { type: 'hangup', extension: null, queue: null, announcement: null, number: null } }
      if (path === '/api/v1/telephony/settings') return SETTINGS
      if (path === '/api/v1/telephony/settings/options') return OPTIONS
      if (path === '/api/v1/telephony/extensions') return EXTENSIONS
      if (path === '/api/v1/telephony/prompts') return { items: [{ id: 4, name: 'Consent', durationMs: 1000 }], total: 1 }
      return { items: [], total: 0 }
    })
    const screen = mount('TelephonyQueueForm', { backTo: '/settings/apps/telephony#queues', callbackAvailable: true }, $api)
    await screen.settle()
    await screen.update('telephony-queue-name', 'Support')
    await screen.update('telephony-queue-number', '6000')
    await screen.update('telephony-queue-callback-enabled', true)
    byTestId(screen.root, 'telephony-queue-form').props.onSubmit({ preventDefault: vi.fn() })
    await screen.settle()
    expect($api.mock.calls.some(call => call[1]?.method === 'POST')).toBe(false)
    await screen.update('telephony-queue-callback-prompt', '4')
    await screen.update('telephony-queue-callback-delay', 60)
    byTestId(screen.root, 'telephony-queue-form').props.onSubmit({ preventDefault: vi.fn() })
    await screen.settle()
    expect($api.mock.calls.find(call => call[1]?.method === 'POST')![1].body).toMatchObject({ callbackEnabled: true, callbackDelaySeconds: 60, callbackPromptId: 4 })
    screen.app.unmount()
  })

  it.each([true, false])('closes only the recording choice while support is locked (%s)', async (locked) => {
    const $api = vi.fn(async (path: string, _options?: { method?: string; body?: TelephonyQueueWrite }) => {
      if (path === '/api/v1/telephony/settings') return SETTINGS
      return path === '/api/v1/telephony/settings/options' ? OPTIONS : { items: [], total: 0 }
    })
    const screen = mount('TelephonyQueueForm', { backTo: '/settings/apps/telephony#queues' }, $api, undefined, locked)
    await screen.settle()
    expect(byTestId(screen.root, 'telephony-queue-recording').props.disabled).toBe(locked)
    expect(byTestId(screen.root, 'telephony-queue-strategy').props.disabled).toBe(false)
    await screen.update('telephony-queue-name', 'الدعم')
    await screen.update('telephony-queue-number', '6000')
    byTestId(screen.root, 'telephony-queue-form').props.onSubmit({ preventDefault: vi.fn() })
    await screen.settle()
    const body = $api.mock.calls.find(call => call[1]?.method === 'POST')![1]!.body!
    expect('recording' in body).toBe(!locked)
    screen.app.unmount()
  })

  it('starts a new queue from the defaults and posts a contract write with ordered members', async () => {
    const $api = vi.fn(async (path: string, options: { method?: string; body?: TelephonyQueueWrite }) => {
      if (options.method === 'POST') {
        return {
          ...options.body, id: 8, companyId: 1, members: [],
          noAnswerDestination: { type: 'hangup', extension: null, queue: null, announcement: null, number: null },
        }
      }
      if (path === '/api/v1/telephony/settings') return SETTINGS
      if (path === '/api/v1/telephony/settings/options') return OPTIONS
      if (path === '/api/v1/telephony/extensions') return EXTENSIONS
      return { items: [], total: 0 }
    })
    const screen = mount('TelephonyQueueForm', { backTo: '/settings/apps/telephony#queues' }, $api)
    await screen.settle()

    await screen.update('telephony-queue-name', 'الدعم')
    await screen.update('telephony-queue-number', '6000')
    await screen.update('telephony-queue-member-add', '10')
    await screen.update('telephony-queue-member-add', '11')
    byTestId(screen.root, 'telephony-queue-member-up-11').props.onClick()
    await Vue.nextTick()
    byTestId(screen.root, 'telephony-queue-form').props.onSubmit({ preventDefault: vi.fn() })
    await screen.settle()

    const body = $api.mock.calls.find(call => call[1]?.method === 'POST')![1].body
    expect(contracts.TelephonyQueueWriteSchema.parse(body)).toEqual({
      name: 'الدعم',
      number: '6000',
      active: true,
      strategy: 'round_robin',
      members: [{ extensionId: 11, position: 1 }, { extensionId: 10, position: 2 }],
      maxWaitSeconds: 600,
      maxWaitingCallers: 7,
      noAnswerRetries: 3,
      holdMusic: 'ringback',
      positionAnnouncement: false,
      waitTimeAnnouncement: false,
      positionAnnouncementSeconds: 45,
      recording: 'policy',
      callbackEnabled: false, callbackDelaySeconds: 30, callbackPromptId: null,
      noAnswerDestination: { type: 'hangup' },
    })
    screen.app.unmount()
  })

  it('supports stepped create mode with v-show visibility, per-step validation, next interception, and server error-step mapping', async () => {
    const onNext = vi.fn()
    const onPrev = vi.fn()
    const onErrorStep = vi.fn()
    const onSaved = vi.fn()
    const $api = vi.fn(async (path: string, options: { method?: string; body?: TelephonyQueueWrite }) => {
      if (options.method === 'POST') {
        return {
          ...options.body, id: 9, companyId: 1, members: [],
          noAnswerDestination: { type: 'hangup', extension: null, queue: null, announcement: null, number: null },
        }
      }
      if (path === '/api/v1/telephony/settings') return SETTINGS
      if (path === '/api/v1/telephony/settings/options') return OPTIONS
      if (path === '/api/v1/telephony/extensions') return EXTENSIONS
      if (path === '/api/v1/telephony/prompts') return { items: [{ id: 4, name: 'Consent', durationMs: 1000 }], total: 1 }
      return { items: [], total: 0 }
    })
    const screen = mount('TelephonyQueueForm', {
      backTo: '/settings/apps/telephony#queues',
      callbackAvailable: true,
      activeStep: 'basics',
      onNext,
      onPrev,
      onErrorStep,
      onSaved,
    }, $api)
    await screen.settle()

    // Step 1 (basics): only basics shown, Cancel + Next rendered
    expect(byTestId(screen.root, 'telephony-queue-step-basics').style.display).toBeFalsy()
    expect(byTestId(screen.root, 'telephony-queue-step-members').style.display).toBe('none')
    expect(byTestId(screen.root, 'telephony-queue-step-waiting').style.display).toBe('none')
    expect(byTestId(screen.root, 'telephony-queue-step-fallback').style.display).toBe('none')
    expect(byTestId(screen.root, 'telephony-queue-cancel')).toBeDefined()
    expect(byTestId(screen.root, 'telephony-queue-prev')).toBeUndefined()
    expect(byTestId(screen.root, 'telephony-queue-next')).toBeDefined()
    expect(byTestId(screen.root, 'telephony-queue-submit')).toBeUndefined()

    // validateStep('basics') catches empty name and invalid number
    expect(screen.componentRef.value!.validateStep('basics')).toBe(false)
    await screen.update('telephony-queue-name', 'الدعم')
    expect(screen.componentRef.value!.validateStep('basics')).toBe(false)
    await screen.update('telephony-queue-number', '6000')
    expect(screen.componentRef.value!.validateStep('basics')).toBe(true)

    // Enter / form submit on non-last step emits next instead of posting
    byTestId(screen.root, 'telephony-queue-form').props.onSubmit({ preventDefault: vi.fn() })
    await Vue.nextTick()
    expect(onNext).toHaveBeenCalledTimes(1)
    expect($api.mock.calls.some(call => call[1]?.method === 'POST')).toBe(false)

    // Step 3 (waiting): callback prompt validation runs on waiting step
    screen.props.activeStep = 'waiting'
    await Vue.nextTick()
    expect(byTestId(screen.root, 'telephony-queue-step-waiting').style.display).toBeFalsy()
    expect(byTestId(screen.root, 'telephony-queue-prev')).toBeDefined()
    byTestId(screen.root, 'telephony-queue-prev').props.onClick()
    expect(onPrev).toHaveBeenCalledTimes(1)

    await screen.update('telephony-queue-callback-enabled', true)
    expect(screen.componentRef.value!.validateStep('waiting')).toBe(false)
    await screen.update('telephony-queue-callback-prompt', '4')
    expect(screen.componentRef.value!.validateStep('waiting')).toBe(true)

    // Step 4 (fallback): Submit shown; server 422 on number jumps to basics
    screen.props.activeStep = 'fallback'
    await Vue.nextTick()
    expect(byTestId(screen.root, 'telephony-queue-submit')).toBeDefined()
    expect(byTestId(screen.root, 'telephony-queue-next')).toBeUndefined()

    $api.mockRejectedValueOnce(new ApiError(422, 'invalid', 'Number in use', 'number'))
    byTestId(screen.root, 'telephony-queue-form').props.onSubmit({ preventDefault: vi.fn() })
    await screen.settle()
    expect(onErrorStep).toHaveBeenCalledWith('basics')
    expect(byTestId(screen.root, 'telephony-queue-form-error')).toBeDefined()

    // Retrying succeeds
    byTestId(screen.root, 'telephony-queue-form').props.onSubmit({ preventDefault: vi.fn() })
    await screen.settle()
    expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ id: 9 }))
    screen.app.unmount()

    // Non-stepped mode (no activeStep): all four blocks stay visible
    const full = mount('TelephonyQueueForm', { backTo: '/settings/apps/telephony#queues' }, $api)
    await full.settle()
    for (const step of ['basics', 'members', 'waiting', 'fallback']) {
      expect(byTestId(full.root, `telephony-queue-step-${step}`).style.display).toBeFalsy()
    }
    expect(byTestId(full.root, 'telephony-queue-next')).toBeUndefined()
    expect(byTestId(full.root, 'telephony-queue-submit')).toBeDefined()
    full.app.unmount()
  })
})

describe('the telephony queue settings card', () => {
  it('saves its eight fields and leaves the recording fields alone', async () => {
    const $api = vi.fn(async (path: string, options: { method?: string; body?: Partial<TelephonySettings> }) => {
      if (options.method === 'PATCH') return { ...SETTINGS, ...options.body }
      return path === '/api/v1/telephony/settings' ? SETTINGS : OPTIONS
    })
    const screen = mount('TelephonyQueueSettingsCard', { id: 'queueSettings', canEdit: true }, $api)
    await screen.settle()

    await screen.update('telephony-agent-status-policy', 'supervisor')
    await screen.update('telephony-setting-queueRingSeconds', 30)
    byTestId(screen.root, 'save').props.onClick()
    await screen.settle()

    const { recordingPolicy: _policy, recordingAnnouncement: _announcement, recordingRetentionDays: _days, reportHandleTimeMode: _handle, reportExportPolicy: _export, monitorAgentNotice: _notice, ...own } = SETTINGS
    expect($api.mock.calls.find(call => call[1]?.method === 'PATCH')![1].body).toEqual({ ...own, agentStatusPolicy: 'supervisor', queueRingSeconds: 30 })
    screen.app.unmount()
  })
})
