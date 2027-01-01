import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as contracts from '@liwan/contracts'
import {
  TelephonyExtensionListSchema,
  TelephonyLineHostInfoSchema,
  TelephonyLineListSchema,
  TelephonyLineSchema,
  TelephonyLineWriteSchema,
  type TelephonyLine,
  type TelephonyLineList,
  type TelephonyLineProvisioning,
  type TelephonyLineWrite,
} from '@liwan/contracts'
import ts from 'typescript'
import * as Vue from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../../../composables/useApi'
import * as destinationDraft from '../../../../../composables/telephony/destinationDraft'
import * as linePresentation from '../../../../../composables/telephony/linePresentation'
import { useTelephonyProvisioning } from '../../../../../composables/telephony/useTelephonyProvisioning'

/*
 * Behavior tests for `TelephonyLinesCard`, `TelephonyProvisioningBanner`, and `TelephonyLineForm` compiled from their
 * real SFCs into host nodes. Verifies contract schemas, live testing, DID-to-extension routing, session/company-scoped
 * one-time mode `b` provisioning display/dismissal, write-only password handling, cross-mode edit locking,
 * field-level 422 refusals, and hydration gating.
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
const text = (root: HostNode): string => root.text + root.children.map(text).join('')
const byTestId = (root: HostNode, id: string) => all(root).find(el => el.props['data-testid'] === id)

function compileSfc(relativePath: string, id: string) {
  const filename = new URL(relativePath, import.meta.url).pathname
  return ts.transpileModule(
    compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id, inlineTemplate: true }).content,
    { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true } },
  ).outputText
}

const compiledBanner = compileSfc('../../../../../components/telephony/TelephonyProvisioningBanner.vue', 'telephony-provisioning-banner')
const compiledLinesCard = compileSfc('../../../../../components/telephony/TelephonyLinesCard.vue', 'telephony-lines-card')
const compiledLineForm = compileSfc('../../../../../components/telephony/TelephonyLineForm.vue', 'telephony-line-form')
const compiledDestinationField = compileSfc('../../../../../components/telephony/TelephonyDestinationField.vue', 'telephony-destination-field')
const compiledPresentation = ts.transpileModule(
  readFileSync(new URL('../../../../../composables/telephony/queuePresentation.ts', import.meta.url).pathname, 'utf8'),
  { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true } },
).outputText

interface SessionIdentity { id: number; company: { id: number }; tz?: string }
const SESSION_USER: SessionIdentity = { id: 7, company: { id: 1 }, tz: 'Asia/Riyadh' }

const NOWHERE = { extension: null, queue: null, announcement: null, number: null }
const TO_AHMED = { ...NOWHERE, type: 'extension' as const, extension: { id: 10, number: '1001', userName: 'أحمد' } }
const TO_SUPPORT = { ...NOWHERE, type: 'queue' as const, queue: { id: 8, name: 'الدعم' } }

const TRUNK: TelephonyLine = {
  id: 1,
  name: 'Main STC Trunk',
  kind: 'sip_trunk',
  mode: 'a',
  authMethod: 'credentials',
  providerHost: 'sip.stc.example',
  providerPort: 5060,
  authUsername: 'stc-user',
  numbers: [
    { number: '+966115000001', followBusinessHours: false, destination: TO_AHMED },
    { number: '+966115000002', followBusinessHours: false, destination: null },
    { number: '+966115000003', followBusinessHours: false, destination: TO_SUPPORT },
  ],
  remoteExtensionRanges: [],
  outboundFormat: '0',
  callerId: '+966115000001',
  maxConcurrent: 10,
  state: 'connected',
  stateDetail: null,
  lastTestedAt: '2026-12-01T10:00:00Z',
  isDefaultOutbound: true,
}

const GATEWAY: TelephonyLine = {
  id: 2,
  name: 'Riyadh GSM Gateway',
  kind: 'mobile_gateway',
  mode: 'b',
  authMethod: 'credentials',
  providerHost: null,
  providerPort: 5060,
  authUsername: 'gw-line-2',
  numbers: [],
  remoteExtensionRanges: [],
  outboundFormat: null,
  callerId: null,
  maxConcurrent: 4,
  state: 'failed',
  stateDetail: '403 Forbidden',
  lastTestedAt: '2026-12-01T10:05:00Z',
  isDefaultOutbound: false,
}

const PROVISIONING: TelephonyLineProvisioning = {
  deviceUsername: 'gw-device-9',
  devicePassword: 'one-time-secret-password',
  sipHost: 'acme.pbx.liwan.test',
  sipPort: 5060,
}

const HOST_INFO = {
  agentConfigured: true,
  staticAddress: '198.51.100.42',
  sipHost: 'acme.pbx.liwan.test',
  sipPort: 5060,
}

const EXTENSIONS = {
  items: [
    { id: 10, number: '1001', user: { id: 7, name: 'أحمد' }, active: true },
    { id: 11, number: '1002', user: null, active: true },
  ],
  total: 2,
}

function fakeVueQuery() {
  const entries = new Map<string, { data: Vue.Ref<unknown>; error: Vue.Ref<unknown>; isLoading: Vue.Ref<boolean>; run: () => Promise<void> }>()
  const keyOf = (key: unknown) => JSON.stringify(key)
  const useQuery = (options: { queryKey: unknown; enabled?: Vue.ComputedRef<boolean>; queryFn: (context: { signal: undefined }) => Promise<unknown> }) => {
    const k = keyOf(options.queryKey)
    const run = async () => {
      const entry = entries.get(k)!
      try {
        entry.data.value = await options.queryFn({ signal: undefined })
        entry.error.value = null
      } catch (error) {
        entry.error.value = error
      } finally {
        entry.isLoading.value = false
      }
    }
    const entry = { data: Vue.ref<unknown>(undefined), error: Vue.ref<unknown>(null), isLoading: Vue.ref(true), run }
    entries.set(k, entry)
    if (options.enabled?.value ?? true) void run()
    return { ...entry, refetch: async () => { await run(); return { isError: entry.error.value !== null } } }
  }
  const getQueryData = vi.fn((key: unknown) => entries.get(keyOf(key))?.data.value)
  const setQueryData = vi.fn((key: unknown, next: unknown) => {
    const entry = entries.get(keyOf(key))
    if (entry) entry.data.value = typeof next === 'function' ? next(entry.data.value) : next
  })
  return { useQuery, useQueryClient: () => ({ getQueryData, setQueryData }), getQueryData, setQueryData }
}

function registerStubs(app: Vue.App) {
  app.component('SharedRecordSection', Vue.defineComponent({
    inheritAttrs: false,
    props: ['id', 'title', 'description', 'variant'],
    setup(props, { slots, attrs }) {
      return () => Vue.h('section', { ...attrs, 'data-id': props.id, 'data-title': props.title }, [
        slots.actions?.(),
        slots.default?.(),
      ])
    },
  }))
  app.component('SharedSubCard', Vue.defineComponent({
    inheritAttrs: false,
    props: ['as', 'tone'],
    setup(props, { slots, attrs }) {
      return () => Vue.h(props.as || 'div', attrs, slots.default?.())
    },
  }))
  app.component('SharedPageState', Vue.defineComponent({
    props: ['loading', 'error'],
    emits: ['retry'],
    setup(props, { slots }) {
      return () => props.loading ? Vue.h('div', { 'data-testid': 'loading' })
        : props.error ? Vue.h('div', { 'data-testid': 'error' })
          : Vue.h('div', { 'data-testid': 'content' }, slots.default?.())
    },
  }))
  app.component('SharedStatusBadge', Vue.defineComponent({
    inheritAttrs: false,
    props: ['tone', 'label'],
    setup(props, { attrs }) {
      return () => Vue.h('span', { ...attrs, 'data-tone': props.tone }, props.label)
    },
  }))
  app.component('SharedEmptyState', Vue.defineComponent({
    inheritAttrs: false,
    props: ['title', 'description', 'icon'],
    setup(props, { slots, attrs }) {
      return () => Vue.h('div', attrs, [Vue.h('p', null, props.title), Vue.h('p', null, props.description), slots.action?.()])
    },
  }))
  app.component('SharedFormSection', Vue.defineComponent({
    props: ['title', 'description', 'panel'],
    setup(props, { slots }) {
      return () => Vue.h('section', { 'data-section-title': props.title }, slots.default?.())
    },
  }))
  app.component('SharedFormActions', Vue.defineComponent({
    setup(_props, { slots }) {
      return () => Vue.h('div', { 'data-testid': 'form-actions' }, slots.default?.())
    },
  }))
  app.component('SharedUnsavedChanges', Vue.defineComponent({
    props: ['dirty'],
    setup(props) {
      return () => Vue.h('div', { 'data-testid': 'unsaved', 'data-dirty': props.dirty ? 'true' : 'false' })
    },
  }))
  app.component('SharedOptionCards', Vue.defineComponent({
    inheritAttrs: false,
    props: ['modelValue', 'options', 'label', 'disabled'],
    emits: ['update:modelValue'],
    setup(props, { emit, attrs }) {
      return () => Vue.h('div', {
        ...attrs,
        'data-value': props.modelValue,
        onPick: (value: string) => emit('update:modelValue', value),
      }, (props.options ?? []).map((opt: { value: string; label: string; disabled?: boolean; disabledReason?: string }) =>
        Vue.h('button', {
          type: 'button',
          'data-option': opt.value,
          disabled: Boolean(props.disabled || opt.disabled),
          'data-disabled-reason': opt.disabledReason || '',
          onClick: () => !opt.disabled && emit('update:modelValue', opt.value),
        }, opt.label),
      ))
    },
  }))
  app.component('SharedSettingRow', Vue.defineComponent({ setup(_, { slots }) { return () => Vue.h('div', null, slots.default?.()) } }))
  app.component('UFormField', Vue.defineComponent({
    props: ['label', 'help', 'error', 'name'],
    setup(props, { slots }) {
      return () => Vue.h('div', { 'data-testid': `field-${props.name}`, 'data-help': props.help || '' }, [
        Vue.h('label', null, props.label),
        slots.default?.(),
        ...(props.error ? [Vue.h('p', { role: 'alert', 'data-testid': `error-${props.name}` }, props.error)] : []),
      ])
    },
  }))
  app.component('UInput', Vue.defineComponent({
    inheritAttrs: false,
    props: ['modelValue', 'disabled', 'type'],
    emits: ['update:modelValue'],
    setup(props, { emit, attrs }) {
      return () => Vue.h('input', {
        ...attrs,
        type: props.type || 'text',
        value: props.modelValue,
        disabled: props.disabled,
        onInput: (event: { value: string }) => emit('update:modelValue', event.value),
      })
    },
  }))
  app.component('USwitch', Vue.defineComponent({
    props: ['modelValue', 'disabled'], emits: ['update:modelValue'],
    setup(props, { attrs, emit }) {
      return () => Vue.h('input', { ...attrs, checked: props.modelValue, disabled: props.disabled, onToggle: (value: boolean) => emit('update:modelValue', value) })
    },
  }))
  app.component('UInputNumber', Vue.defineComponent({
    inheritAttrs: false,
    props: ['modelValue', 'disabled'],
    emits: ['update:modelValue'],
    setup(props, { emit, attrs }) {
      return () => Vue.h('input', {
        ...attrs,
        type: 'number',
        value: props.modelValue,
        disabled: props.disabled,
        onInput: (event: { value: number }) => emit('update:modelValue', event.value),
      })
    },
  }))
  app.component('USelect', Vue.defineComponent({
    inheritAttrs: false,
    props: ['modelValue', 'items', 'disabled'],
    emits: ['update:modelValue'],
    setup(props, { emit, attrs }) {
      return () => Vue.h('select', {
        ...attrs,
        value: props.modelValue,
        disabled: props.disabled,
        'data-items': props.items,
        onPick: (value: string) => emit('update:modelValue', value),
      })
    },
  }))
  app.component('UButton', Vue.defineComponent({
    inheritAttrs: false,
    props: ['disabled', 'loading', 'label', 'to', 'type'],
    setup(props, { slots, attrs }) {
      return () => Vue.h('button', { ...attrs, type: props.type || 'button', disabled: props.disabled, 'data-to': props.to }, slots.default?.() ?? props.label)
    },
  }))
  app.component('UBadge', Vue.defineComponent({
    inheritAttrs: false,
    setup(_props, { slots, attrs }) {
      return () => Vue.h('span', attrs, slots.default?.())
    },
  }))
  app.component('UIcon', Vue.defineComponent({
    props: ['name'],
    setup(props) {
      return () => Vue.h('span', { 'data-icon': props.name })
    },
  }))
  app.component('UAlert', Vue.defineComponent({
    inheritAttrs: false,
    props: ['description', 'title'],
    setup(props, { slots, attrs }) {
      return () => Vue.h('div', { ...attrs, role: 'alert' }, [
        props.title ? Vue.h('p', null, props.title) : null,
        slots.description ? slots.description() : (props.description || ''),
      ])
    },
  }))
}

function evalModule(code: string, exports: object, modules: Record<string, unknown>, globals: Record<string, unknown>) {
  const require = (specifier: string) => {
    if (specifier in modules) return modules[specifier]
    throw new Error(`Unexpected import ${specifier}`)
  }
  new Function('require', 'exports', ...Object.keys(globals), code)(require, exports, ...Object.values(globals))
}

function evalSfc(code: string, modules: Record<string, unknown>, globals: Record<string, unknown>): Vue.Component {
  const exports: { default?: Vue.Component } = {}
  evalModule(code, exports, modules, globals)
  return exports.default!
}

let stateBag = new Map<string, Vue.Ref<unknown>>()
let currentMe = Vue.ref<SessionIdentity | null>(SESSION_USER)

function resetNuxtGlobals(meValue: SessionIdentity | null = SESSION_USER) {
  stateBag = new Map()
  currentMe = Vue.ref<SessionIdentity | null>(meValue)
  vi.stubGlobal('useState', <T>(key: string, init: () => T) => {
    if (!stateBag.has(key)) stateBag.set(key, Vue.ref(init()))
    return stateBag.get(key) as Vue.Ref<T>
  })
  vi.stubGlobal('useMe', () => ({ me: currentMe }))
}

function loadLinesCard($api: ReturnType<typeof vi.fn>, canEdit: boolean, hydrated = Vue.ref(true)) {
  const query = fakeVueQuery()
  const baseGlobals = {
    ref: Vue.ref, computed: Vue.computed, watch: Vue.watch, onBeforeUnmount: Vue.onBeforeUnmount,
    useI18n: () => ({ t: (key: string) => key }),
    useHydrated: () => hydrated,
    useApi: () => ({ $api }),
    useMe: () => ({ me: currentMe }),
  }
  const banner = evalSfc(compiledBanner, { vue: Vue }, baseGlobals)
  const card = evalSfc(compiledLinesCard, {
    vue: Vue,
    '@tanstack/vue-query': query,
    '@liwan/contracts': { TelephonyLineListSchema, TelephonyLineSchema },
    '@/composables/useApi': { ApiError },
    '@/composables/telephony/linePresentation': linePresentation,
    '@/composables/telephony/useTelephonyProvisioning': { useTelephonyProvisioning },
    './TelephonyProvisioningBanner.vue': banner,
  }, baseGlobals)

  const app = renderer.createApp({ render: () => Vue.h(card, { id: 'lines', canEdit }) })
  const errors: unknown[] = []
  app.config.errorHandler = (error: unknown) => { errors.push(error) }
  registerStubs(app)
  const root = node()
  app.mount(root)
  return { app, root, errors, hydrated, setQueryData: query.setQueryData }
}

function loadLineForm(
  $api: ReturnType<typeof vi.fn>,
  plainProps: { line?: TelephonyLine; backTo?: string; queues?: boolean; ivr?: boolean; activeStep?: 'basics' | 'connection' | 'numbers' | 'outbound' } = {},
  hydrated = Vue.ref(true),
) {
  const props = Vue.reactive(plainProps)
  const query = fakeVueQuery()
  const onSaved = vi.fn()
  const onNext = vi.fn()
  const onPrev = vi.fn()
  const onErrorStep = vi.fn()
  const formRef = Vue.ref<{ validateStep: (step: 'basics' | 'connection' | 'numbers' | 'outbound') => boolean; submit: () => Promise<void>; isPending: Vue.Ref<boolean> } | null>(null)
  const baseGlobals = {
    ref: Vue.ref, reactive: Vue.reactive, computed: Vue.computed, watch: Vue.watch, onBeforeUnmount: Vue.onBeforeUnmount,
    useI18n: () => ({ t: (key: string) => key }),
    useHydrated: () => hydrated,
    useApi: () => ({ $api }),
    useMe: () => ({ me: currentMe }),
  }
  const presentation = {}
  evalModule(compiledPresentation, presentation, { '@tanstack/vue-query': query, '@liwan/contracts': contracts, './linePresentation': linePresentation }, baseGlobals)
  const form = evalSfc(compiledLineForm, {
    vue: Vue,
    '@tanstack/vue-query': query,
    '@liwan/contracts': { TelephonyLineHostInfoSchema, TelephonyLineWriteSchema },
    '@/composables/useApi': { ApiError },
    '@/composables/telephony/destinationDraft': destinationDraft,
    '@/composables/telephony/linePresentation': linePresentation,
    '@/composables/telephony/queuePresentation': presentation,
    '@/composables/telephony/useTelephonyProvisioning': { useTelephonyProvisioning },
    '@/modules/registry': { hasFeature: (_me: unknown, feature: string) => feature === 'telephony.ivr' ? props.ivr === true : props.queues === true },
    './TelephonyDestinationField.vue': evalSfc(compiledDestinationField, { vue: Vue }, baseGlobals),
  }, baseGlobals)

  const app = renderer.createApp({
    render: () => Vue.h(form, {
      ref: formRef,
      line: props.line,
      backTo: props.backTo ?? '/settings/apps/telephony#lines',
      activeStep: props.activeStep,
      onSaved,
      onNext,
      onPrev,
      onErrorStep,
    }),
  })
  const errors: unknown[] = []
  app.config.errorHandler = (error: unknown) => { errors.push(error) }
  registerStubs(app)
  const root = node()
  app.mount(root)
  return { app, root, errors, hydrated, onSaved, onNext, onPrev, onErrorStep, formRef, props, setQueryData: query.setQueryData }
}

const settle = async (screen: { errors: unknown[] }) => {
  for (let round = 0; round < 4; round++) { await new Promise(resolve => setTimeout(resolve)); await Vue.nextTick() }
  expect(screen.errors).toEqual([])
}

describe('the telephony lines settings card', () => {
  beforeEach(() => {
    resetNuxtGlobals()
  })

  it('reads lines under the contract and renders status tones, default badge, DIDs, and routing', async () => {
    const list: TelephonyLineList = { items: [TRUNK, GATEWAY], total: 2 }
    const $api = vi.fn(async () => list)
    const screen = loadLinesCard($api, true)
    await settle(screen)

    expect($api).toHaveBeenCalledWith('/api/v1/telephony/lines', { schema: TelephonyLineListSchema, signal: undefined })
    expect(byTestId(screen.root, 'telephony-line-state-1')?.props['data-tone']).toBe('success')
    expect(byTestId(screen.root, 'telephony-line-state-2')?.props['data-tone']).toBe('destructive')
    expect(byTestId(screen.root, 'telephony-line-default-1')).toBeTruthy()
    expect(byTestId(screen.root, 'telephony-line-default-2')).toBeUndefined()
    expect(text(byTestId(screen.root, 'telephony-line-detail-2')!)).toContain('403 Forbidden')

    const numbersText = text(byTestId(screen.root, 'telephony-line-numbers-1')!)
    expect(numbersText).toContain('+966115000001')
    expect(numbersText).toContain('1001')
    expect(numbersText).toContain('أحمد')
    expect(numbersText).toContain('+966115000002')
    expect(numbersText).toContain('telephony.settings.lineNumberUnrouted')
    expect(numbersText).toContain('telephony.destination.queueNamed')

    expect(byTestId(screen.root, 'telephony-line-edit-1')?.props['data-to']).toBe('/settings/apps/telephony/lines/1/edit')
    screen.app.unmount()
  })

  it('shows the empty state when the company has no lines and hides add/edit controls for viewers', async () => {
    const emptyApi = vi.fn(async () => ({ items: [], total: 0 }))
    const editor = loadLinesCard(emptyApi, true)
    await settle(editor)
    expect(byTestId(editor.root, 'telephony-lines-empty')).toBeTruthy()
    expect(byTestId(editor.root, 'telephony-line-add-empty')).toBeTruthy()
    editor.app.unmount()

    const viewer = loadLinesCard(vi.fn(async () => ({ items: [TRUNK], total: 1 })), false)
    await settle(viewer)
    expect(byTestId(viewer.root, 'telephony-line-add')).toBeUndefined()
    expect(byTestId(viewer.root, 'telephony-line-test-1')).toBeUndefined()
    expect(byTestId(viewer.root, 'telephony-line-edit-1')).toBeUndefined()
    viewer.app.unmount()
  })

  it('runs a live line test via POST, updates the cache, and surfaces errors on failure', async () => {
    const testedGateway: TelephonyLine = { ...GATEWAY, state: 'connected', stateDetail: null, isDefaultOutbound: false }
    const $api = vi.fn(async (path: string, options: { method?: string }) => {
      if (options.method === 'POST' && path === '/api/v1/telephony/lines/2/test') return testedGateway
      return { items: [TRUNK, GATEWAY], total: 2 }
    })
    const screen = loadLinesCard($api, true)
    await settle(screen)

    byTestId(screen.root, 'telephony-line-test-2')!.props.onClick()
    await settle(screen)
    expect($api).toHaveBeenCalledWith('/api/v1/telephony/lines/2/test', { method: 'POST', schema: TelephonyLineSchema })
    expect(byTestId(screen.root, 'telephony-line-state-2')?.props['data-tone']).toBe('success')

    $api.mockRejectedValueOnce(new ApiError(502, 'agent_error', 'PBX unreachable'))
    byTestId(screen.root, 'telephony-line-test-1')!.props.onClick()
    await settle(screen)
    expect(text(byTestId(screen.root, 'telephony-line-test-error')!)).toContain('PBX unreachable')
    screen.app.unmount()
  })

  it('renders and dismisses the transient one-time provisioning banner only when the line belongs to the current list', async () => {
    const prov = useTelephonyProvisioning()
    // Line 9 is not in this company's lines list -> banner must not be shown
    prov.setProvisioning({
      userId: SESSION_USER.id,
      companyId: SESSION_USER.company.id,
      lineId: 9,
      lineName: 'Other Line',
      provisioning: PROVISIONING,
    })
    const mismatch = loadLinesCard(vi.fn(async () => ({ items: [GATEWAY], total: 1 })), true)
    await settle(mismatch)
    expect(byTestId(mismatch.root, 'telephony-provisioning-banner')).toBeUndefined()
    mismatch.app.unmount()

    // Matching line 2 in this company -> banner is rendered and dismissible
    prov.setProvisioning({
      userId: SESSION_USER.id,
      companyId: SESSION_USER.company.id,
      lineId: 2,
      lineName: 'Riyadh GSM Gateway',
      provisioning: PROVISIONING,
    })
    const screen = loadLinesCard(vi.fn(async () => ({ items: [GATEWAY], total: 1 })), true)
    await settle(screen)

    expect(text(byTestId(screen.root, 'telephony-provisioning-sipHost')!)).toBe('acme.pbx.liwan.test')
    expect(text(byTestId(screen.root, 'telephony-provisioning-deviceUsername')!)).toBe('gw-device-9')
    expect(text(byTestId(screen.root, 'telephony-provisioning-devicePassword')!)).toBe('one-time-secret-password')

    byTestId(screen.root, 'telephony-provisioning-dismiss')!.props.onClick()
    await settle(screen)
    expect(byTestId(screen.root, 'telephony-provisioning-banner')).toBeUndefined()
    expect(prov.provisioning.value).toBeNull()
    screen.app.unmount()
  })

  it('keeps interactive actions disabled until hydrated', async () => {
    const hydrated = Vue.ref(false)
    const screen = loadLinesCard(vi.fn(async () => ({ items: [TRUNK], total: 1 })), true, hydrated)
    await settle(screen)
    expect(byTestId(screen.root, 'telephony-line-add')?.props.disabled).toBe(true)
    expect(byTestId(screen.root, 'telephony-line-test-1')?.props.disabled).toBe(true)

    hydrated.value = true
    await Vue.nextTick()
    expect(byTestId(screen.root, 'telephony-line-add')?.props.disabled).toBe(false)
    expect(byTestId(screen.root, 'telephony-line-test-1')?.props.disabled).toBe(false)
    screen.app.unmount()
  })
})

describe('the telephony line create and edit form', () => {
  beforeEach(() => {
    resetNuxtGlobals()
  })

  it('shows disabled existing_pbx option, displays static IP for IP auth, and creates a mode b gateway with scoped one-time provisioning', async () => {
    const created: TelephonyLineWrite = {
      ...GATEWAY,
      id: 9,
      name: 'Branch GSM',
      numbers: [{ number: '+966501112223', followBusinessHours: false, destination: TO_AHMED }],
      provisioning: PROVISIONING,
    }
    const $api = vi.fn(async (path: string, options: { method?: string; body?: unknown }) => {
      if (path === '/api/v1/telephony/extensions') return EXTENSIONS
      if (path === '/api/v1/telephony/lines/host-info') return HOST_INFO
      if (path === '/api/v1/telephony/lines' && options.method === 'POST') return created
      throw new Error(`Unexpected call ${path}`)
    })
    const screen = loadLineForm($api)
    await settle(screen)

    // existing_pbx option is disabled with a reason
    const existingPbxBtn = all(screen.root).find(el => el.props['data-option'] === 'existing_pbx')
    expect(existingPbxBtn?.props.disabled).toBe(true)
    expect(existingPbxBtn?.props['data-disabled-reason']).toBe('telephony.settings.lineKindExistingPbxSoon')

    // Switching SIP trunk auth to IP reveals the static address from host-info
    byTestId(screen.root, 'telephony-line-auth-method')!.props.onPick('ip')
    await Vue.nextTick()
    expect(text(byTestId(screen.root, 'telephony-line-static-ip')!)).toContain('198.51.100.42')

    // Switching to mobile_gateway shows gateway info and submits mode b payload with routed DID
    byTestId(screen.root, 'telephony-line-kind')!.props.onPick('mobile_gateway')
    await Vue.nextTick()
    expect(byTestId(screen.root, 'telephony-line-gateway-alert')).toBeTruthy()

    byTestId(screen.root, 'telephony-line-name')!.props.onInput({ value: 'Branch GSM' })
    byTestId(screen.root, 'telephony-line-add-number')!.props.onClick()
    await Vue.nextTick()
    byTestId(screen.root, 'telephony-line-number-input-0')!.props.onInput({ value: '+966501112223' })
    // Without the queues feature a number offers no queue destination, and no queue is ever asked for
    const types = () => (byTestId(screen.root, 'telephony-line-number-destination-0-type')!.props['data-items'] as { value: string }[]).map(item => item.value)
    expect(types()).toEqual(['none', 'extension'])
    byTestId(screen.root, 'telephony-line-number-destination-0-type')!.props.onPick('extension')
    await Vue.nextTick()

    // A chosen type without its target is refused before anything is sent
    byTestId(screen.root, 'telephony-line-form')!.props.onSubmit({ preventDefault: vi.fn() })
    await settle(screen)
    expect(text(byTestId(screen.root, 'telephony-line-numbers-error')!)).toBe('telephony.destination.incomplete')
    expect($api.mock.calls.some(call => call[1]?.method === 'POST')).toBe(false)

    byTestId(screen.root, 'telephony-line-number-destination-0-extension')!.props.onPick('10')
    await Vue.nextTick()

    byTestId(screen.root, 'telephony-line-form')!.props.onSubmit({ preventDefault: vi.fn() })
    await settle(screen)

    const postCall = $api.mock.calls.find(call => call[1]?.method === 'POST')
    expect(postCall).toEqual([
      '/api/v1/telephony/lines',
      {
        method: 'POST',
        body: {
          name: 'Branch GSM',
          kind: 'mobile_gateway',
          numbers: [{ number: '+966501112223', followBusinessHours: false, destination: { type: 'extension', extensionId: 10 } }],
          callerId: null,
          outboundFormat: null,
          maxConcurrent: 1,
        },
        schema: TelephonyLineWriteSchema,
      },
    ])
    // Provisioning is held in session-scoped state and stripped from query cache
    expect(useTelephonyProvisioning().provisioning.value).toEqual({
      userId: SESSION_USER.id,
      companyId: SESSION_USER.company.id,
      lineId: 9,
      lineName: 'Branch GSM',
      provisioning: PROVISIONING,
    })
    const cachedArg = screen.setQueryData.mock.calls[0]?.[1] as TelephonyLineList
    expect('provisioning' in cachedArg.items[0]!).toBe(false)
    expect(screen.onSaved).toHaveBeenCalledWith(created)
    screen.app.unmount()
  })

  it('disables cross-mode kind options on edit while keeping same-mode options selectable', async () => {
    const $api = vi.fn(async (path: string) => {
      if (path === '/api/v1/telephony/extensions') return EXTENSIONS
      if (path === '/api/v1/telephony/lines/host-info') return HOST_INFO
      throw new Error(`Unexpected call ${path}`)
    })

    // Editing mode `a` (sip_trunk): gateway options are disabled
    const editTrunk = loadLineForm($api, { line: TRUNK })
    await settle(editTrunk)
    expect(byTestId(editTrunk.root, 'field-line-kind')?.props['data-help']).toBe('telephony.settings.lineKindEditHint')
    expect(all(editTrunk.root).find(el => el.props['data-option'] === 'sip_trunk')?.props.disabled).toBe(false)
    expect(all(editTrunk.root).find(el => el.props['data-option'] === 'analog_gateway')?.props.disabled).toBe(true)
    expect(all(editTrunk.root).find(el => el.props['data-option'] === 'mobile_gateway')?.props.disabled).toBe(true)
    // Programmatic cross-mode switch is also ignored
    byTestId(editTrunk.root, 'telephony-line-kind')!.props.onPick('mobile_gateway')
    await Vue.nextTick()
    expect(byTestId(editTrunk.root, 'telephony-line-kind')?.props['data-value']).toBe('sip_trunk')
    editTrunk.app.unmount()

    // Editing mode `b` (mobile_gateway): sip_trunk is disabled, analog_gateway stays enabled
    const editGateway = loadLineForm($api, { line: GATEWAY })
    await settle(editGateway)
    expect(all(editGateway.root).find(el => el.props['data-option'] === 'sip_trunk')?.props.disabled).toBe(true)
    expect(all(editGateway.root).find(el => el.props['data-option'] === 'analog_gateway')?.props.disabled).toBe(false)
    expect(all(editGateway.root).find(el => el.props['data-option'] === 'mobile_gateway')?.props.disabled).toBe(false)
    byTestId(editGateway.root, 'telephony-line-kind')!.props.onPick('analog_gateway')
    await Vue.nextTick()
    expect(byTestId(editGateway.root, 'telephony-line-kind')?.props['data-value']).toBe('analog_gateway')
    editGateway.app.unmount()
  })

  it('retains DID business-hours opt-in when editing and lets the manager opt out', async () => {
    const line = { ...TRUNK, numbers: [{ ...TRUNK.numbers[0]!, followBusinessHours: true }] }
    const $api = vi.fn(async (path: string, options: { method?: string; body?: unknown }) => {
      if (path === '/api/v1/telephony/extensions') return EXTENSIONS
      if (path === '/api/v1/telephony/lines/host-info') return HOST_INFO
      if (options.method === 'PATCH') return { ...line, provisioning: null }
      throw new Error(`Unexpected call ${path}`)
    })
    const screen = loadLineForm($api, { line, ivr: true })
    await settle(screen)
    expect(byTestId(screen.root, 'telephony-line-number-hours-0')?.props.checked).toBe(true)
    byTestId(screen.root, 'telephony-line-form')!.props.onSubmit({ preventDefault: vi.fn() })
    await settle(screen)
    expect($api.mock.calls.find(call => call[1]?.method === 'PATCH')?.[1].body).toMatchObject({ numbers: [{ followBusinessHours: true }] })
    byTestId(screen.root, 'telephony-line-number-hours-0')!.props.onToggle(false)
    await Vue.nextTick()
    byTestId(screen.root, 'telephony-line-form')!.props.onSubmit({ preventDefault: vi.fn() })
    await settle(screen)
    expect($api.mock.calls.filter(call => call[1]?.method === 'PATCH').at(-1)?.[1].body).toMatchObject({ numbers: [{ followBusinessHours: false }] })
    screen.app.unmount()

    const withdrawn = loadLineForm($api, { line, ivr: false })
    await settle(withdrawn)
    expect(byTestId(withdrawn.root, 'telephony-line-number-hours-0')?.props.checked).toBe(true)
    byTestId(withdrawn.root, 'telephony-line-form')!.props.onSubmit({ preventDefault: vi.fn() })
    await settle(withdrawn)
    expect($api.mock.calls.filter(call => call[1]?.method === 'PATCH').at(-1)?.[1].body).toMatchObject({ numbers: [{ followBusinessHours: true }] })
    withdrawn.app.unmount()
  })

  it('without the feature offers the opt-in only on a stored following number and never sends a new one', async () => {
    const line = { ...TRUNK, numbers: [{ ...TRUNK.numbers[0]!, followBusinessHours: true }] }
    const $api = vi.fn(async (path: string, options: { method?: string; body?: unknown }) => {
      if (path === '/api/v1/telephony/extensions') return EXTENSIONS
      if (path === '/api/v1/telephony/lines/host-info') return HOST_INFO
      if (options.method === 'PATCH') return { ...line, provisioning: null }
      throw new Error(`Unexpected call ${path}`)
    })
    const patched = () => $api.mock.calls.filter(call => call[1]?.method === 'PATCH').at(-1)?.[1].body
    const submit = async (screen: ReturnType<typeof loadLineForm>) => {
      byTestId(screen.root, 'telephony-line-form')!.props.onSubmit({ preventDefault: vi.fn() })
      await settle(screen)
    }

    const screen = loadLineForm($api, { line, ivr: false })
    await settle(screen)
    byTestId(screen.root, 'telephony-line-number-hours-0')!.props.onToggle(false)
    await Vue.nextTick()
    await submit(screen)
    expect(patched()).toMatchObject({ numbers: [{ followBusinessHours: false }] })
    screen.app.unmount()

    const retyped = loadLineForm($api, { line, ivr: false })
    await settle(retyped)
    byTestId(retyped.root, 'telephony-line-number-input-0')!.props.onInput({ value: '+966115999999' })
    await Vue.nextTick()
    expect(byTestId(retyped.root, 'telephony-line-number-hours-0')).toBeUndefined()
    await submit(retyped)
    expect(patched()).toMatchObject({ numbers: [{ number: '+966115999999', followBusinessHours: false }] })
    retyped.app.unmount()

    const created = loadLineForm($api, { ivr: false })
    await settle(created)
    expect(byTestId(created.root, 'telephony-line-number-hours-0')).toBeUndefined()
    created.app.unmount()
  })

  it('without the feature drops the opt-in toggle once the saved line no longer follows', async () => {
    const line = { ...TRUNK, numbers: [{ ...TRUNK.numbers[0]!, followBusinessHours: true }] }
    const saved = { ...TRUNK, numbers: [{ ...TRUNK.numbers[0]!, followBusinessHours: false }] }
    const $api = vi.fn(async (path: string, options: { method?: string; body?: unknown }) => {
      if (path === '/api/v1/telephony/extensions') return EXTENSIONS
      if (path === '/api/v1/telephony/lines/host-info') return HOST_INFO
      if (options.method === 'PATCH') return { ...saved, provisioning: null }
      throw new Error(`Unexpected call ${path}`)
    })
    const screen = loadLineForm($api, { line, ivr: false })
    await settle(screen)
    byTestId(screen.root, 'telephony-line-number-hours-0')!.props.onToggle(false)
    await Vue.nextTick()
    byTestId(screen.root, 'telephony-line-form')!.props.onSubmit({ preventDefault: vi.fn() })
    await settle(screen)
    // The form stays mounted; the edit page hands it the saved line.
    screen.props.line = saved
    await settle(screen)
    expect(byTestId(screen.root, 'telephony-line-number-hours-0')).toBeUndefined()
    screen.app.unmount()
  })

  it('routes a number to a queue when the tenant has the queues feature', async () => {
    const $api = vi.fn(async (path: string, options: { method?: string; body?: unknown }) => {
      if (path === '/api/v1/telephony/extensions') return EXTENSIONS
      if (path === '/api/v1/telephony/queues') return { items: [{ id: 8, name: 'الدعم', number: '6000', active: true }], total: 1 }
      if (path === '/api/v1/telephony/lines/host-info') return HOST_INFO
      if (path === '/api/v1/telephony/lines/1' && options.method === 'PATCH') return { ...TRUNK, provisioning: null }
      throw new Error(`Unexpected call ${path}`)
    })
    const screen = loadLineForm($api, { line: TRUNK, queues: true })
    await settle(screen)

    byTestId(screen.root, 'telephony-line-number-destination-1-type')!.props.onPick('queue')
    await Vue.nextTick()
    byTestId(screen.root, 'telephony-line-number-destination-1-queue')!.props.onPick('8')
    await Vue.nextTick()
    byTestId(screen.root, 'telephony-line-form')!.props.onSubmit({ preventDefault: vi.fn() })
    await settle(screen)

    const body = $api.mock.calls.find(call => call[1]?.method === 'PATCH')?.[1].body as { numbers: unknown[] }
    expect(body.numbers).toEqual([
      { number: '+966115000001', followBusinessHours: false, destination: { type: 'extension', extensionId: 10 } },
      { number: '+966115000002', followBusinessHours: false, destination: { type: 'queue', queueId: 8 } },
      { number: '+966115000003', followBusinessHours: false, destination: { type: 'queue', queueId: 8 } },
    ])
    screen.app.unmount()
  })

  it('omits blank password on edit PATCH and displays field-level 422 errors', async () => {
    const $api = vi.fn(async (path: string, options: { method?: string; body?: unknown }) => {
      if (path === '/api/v1/telephony/extensions') return EXTENSIONS
      if (path === '/api/v1/telephony/lines/host-info') return HOST_INFO
      if (path === '/api/v1/telephony/lines/1' && options.method === 'PATCH') {
        return { ...TRUNK, name: 'Updated Trunk', provisioning: null } satisfies TelephonyLineWrite
      }
      throw new Error(`Unexpected call ${path}`)
    })
    const screen = loadLineForm($api, { line: TRUNK })
    await settle(screen)

    byTestId(screen.root, 'telephony-line-name')!.props.onInput({ value: 'Updated Trunk' })
    await Vue.nextTick()
    byTestId(screen.root, 'telephony-line-form')!.props.onSubmit({ preventDefault: vi.fn() })
    await settle(screen)

    const patchCall = $api.mock.calls.find(call => call[1]?.method === 'PATCH')
    const patchBody = patchCall?.[1].body as Record<string, unknown> | undefined
    expect(patchBody).not.toHaveProperty('authPassword')
    expect(patchBody?.name).toBe('Updated Trunk')

    // Field-level 422 error appears under the matching field and in summary alert
    $api.mockRejectedValueOnce(new ApiError(422, 'invalid', 'Invalid host', 'providerHost'))
    byTestId(screen.root, 'telephony-line-provider-host')!.props.onInput({ value: '-bad' })
    await Vue.nextTick()
    byTestId(screen.root, 'telephony-line-form')!.props.onSubmit({ preventDefault: vi.fn() })
    await settle(screen)

    expect(text(byTestId(screen.root, 'error-line-provider-host')!)).toBe('Invalid host')
    expect(text(byTestId(screen.root, 'telephony-line-form-error')!)).toBe('Invalid host')
    screen.app.unmount()
  })

  it('supports stepped create mode with v-show visibility, step validation, next interception, and server error-step mapping', async () => {
    const $api = vi.fn(async (path: string, options: { method?: string }) => {
      if (path === '/api/v1/telephony/extensions') return EXTENSIONS
      if (path === '/api/v1/telephony/lines/host-info') return HOST_INFO
      if (path === '/api/v1/telephony/lines' && options.method === 'POST') {
        return { ...TRUNK, id: 12, provisioning: null } satisfies TelephonyLineWrite
      }
      throw new Error(`Unexpected call ${path}`)
    })
    const screen = loadLineForm($api, { activeStep: 'basics' })
    await settle(screen)

    // Only basics step is visible; step 1 shows Cancel + Next (no Prev, no Submit).
    expect(byTestId(screen.root, 'telephony-line-step-basics')?.style.display).toBeFalsy()
    expect(byTestId(screen.root, 'telephony-line-step-connection')?.style.display).toBe('none')
    expect(byTestId(screen.root, 'telephony-line-step-numbers')?.style.display).toBe('none')
    expect(byTestId(screen.root, 'telephony-line-step-outbound')?.style.display).toBe('none')
    expect(byTestId(screen.root, 'telephony-line-cancel')).toBeTruthy()
    expect(byTestId(screen.root, 'telephony-line-prev')).toBeUndefined()
    expect(byTestId(screen.root, 'telephony-line-next')).toBeTruthy()
    expect(byTestId(screen.root, 'telephony-line-submit')).toBeUndefined()

    // validateStep('basics') blocks empty name and sets name error
    expect(screen.formRef.value!.validateStep('basics')).toBe(false)
    await Vue.nextTick()
    expect(text(byTestId(screen.root, 'error-line-name')!)).toBe('telephony.settings.lineNameRequired')

    byTestId(screen.root, 'telephony-line-name')!.props.onInput({ value: 'Branch Trunk' })
    await Vue.nextTick()
    expect(screen.formRef.value!.validateStep('basics')).toBe(true)

    // Submitting on non-last step emits next instead of calling POST
    byTestId(screen.root, 'telephony-line-form')!.props.onSubmit({ preventDefault: vi.fn() })
    await Vue.nextTick()
    expect(screen.onNext).toHaveBeenCalledTimes(1)
    expect($api.mock.calls.some(call => call[1]?.method === 'POST')).toBe(false)

    // Move to numbers step: Prev + Next visible; incomplete destination fails validateStep('numbers')
    screen.props.activeStep = 'numbers'
    await Vue.nextTick()
    expect(byTestId(screen.root, 'telephony-line-step-numbers')?.style.display).toBeFalsy()
    expect(byTestId(screen.root, 'telephony-line-step-basics')?.style.display).toBe('none')
    expect(byTestId(screen.root, 'telephony-line-prev')).toBeTruthy()
    expect(byTestId(screen.root, 'telephony-line-next')).toBeTruthy()
    byTestId(screen.root, 'telephony-line-prev')!.props.onClick()
    expect(screen.onPrev).toHaveBeenCalledTimes(1)

    byTestId(screen.root, 'telephony-line-add-number')!.props.onClick()
    await Vue.nextTick()
    byTestId(screen.root, 'telephony-line-number-destination-0-type')!.props.onPick('extension')
    await Vue.nextTick()
    expect(screen.formRef.value!.validateStep('numbers')).toBe(false)
    byTestId(screen.root, 'telephony-line-number-destination-0-extension')!.props.onPick('10')
    await Vue.nextTick()
    expect(screen.formRef.value!.validateStep('numbers')).toBe(true)

    // Final step (outbound): Submit button shown; server 422 on providerHost emits error-step('connection')
    screen.props.activeStep = 'outbound'
    await Vue.nextTick()
    expect(byTestId(screen.root, 'telephony-line-submit')).toBeTruthy()
    expect(byTestId(screen.root, 'telephony-line-next')).toBeUndefined()

    $api.mockRejectedValueOnce(new ApiError(422, 'invalid', 'Invalid host', 'providerHost'))
    byTestId(screen.root, 'telephony-line-form')!.props.onSubmit({ preventDefault: vi.fn() })
    await settle(screen)
    expect(screen.onErrorStep).toHaveBeenCalledWith('connection')
    expect(text(byTestId(screen.root, 'telephony-line-form-error')!)).toBe('Invalid host')

    // Retrying succeeds and emits saved
    byTestId(screen.root, 'telephony-line-form')!.props.onSubmit({ preventDefault: vi.fn() })
    await settle(screen)
    expect(screen.onSaved).toHaveBeenCalledWith(expect.objectContaining({ id: 12 }))
    screen.app.unmount()

    // Non-stepped mode (no activeStep): all four sections are visible
    const full = loadLineForm($api, { line: TRUNK })
    await settle(full)
    for (const step of ['basics', 'connection', 'numbers', 'outbound']) {
      expect(byTestId(full.root, `telephony-line-step-${step}`)?.style.display).toBeFalsy()
    }
    expect(byTestId(full.root, 'telephony-line-next')).toBeUndefined()
    expect(byTestId(full.root, 'telephony-line-submit')).toBeTruthy()
    full.app.unmount()
  })
})
