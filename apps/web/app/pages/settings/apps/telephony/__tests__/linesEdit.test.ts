import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import {
  TelephonyLineDeleteSchema,
  TelephonyLineListSchema,
  TelephonyLineSchema,
  TelephonyLineWriteSchema,
  type TelephonyLine,
  type TelephonyLineProvisioning,
  type TelephonyLineWrite,
} from '@liwan/contracts'
import { statusTag } from '@liwan/ui/app/utils/pageHeaderTag'
import ts from 'typescript'
import * as Vue from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { callTime } from '../../../../../components/telephony/callPresentation'
import * as linePresentation from '../../../../../composables/telephony/linePresentation'
import { useTelephonyProvisioning } from '../../../../../composables/telephony/useTelephonyProvisioning'
import { ApiError } from '../../../../../composables/useApi'

/*
 * Behavior tests for:
 * - `useTelephonyProvisioning` session/company scoping (clears on company switch, user switch, or sign-out),
 * - `/settings/apps/telephony/lines/[id]/edit.vue` (live test + error handling, default outbound toggle,
 *   mode `b` credential rotation, inline-confirmed delete, invalid ID 404, and `!canManage` forbidden state),
 * - `/settings/apps/telephony.vue` (`isSubPage` routing between create panel overlay and full edit page).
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

const compiledEditPage = compileSfc('../lines/[id]/edit.vue', 'telephony-line-edit-page')
const compiledSettingsPage = compileSfc('../../telephony.vue', 'telephony-settings-page')
const compiledBanner = compileSfc('../../../../../components/telephony/TelephonyProvisioningBanner.vue', 'telephony-provisioning-banner-edit')

interface SessionIdentity { id: number; company: { id: number }; tz?: string }
const USER_A_CO1: SessionIdentity = { id: 7, company: { id: 1 }, tz: 'Asia/Riyadh' }
const USER_A_CO2: SessionIdentity = { id: 7, company: { id: 2 }, tz: 'Asia/Riyadh' }
const USER_B_CO1: SessionIdentity = { id: 8, company: { id: 1 }, tz: 'Asia/Riyadh' }

const CONNECTED_NON_DEFAULT_TRUNK: TelephonyLine = {
  id: 1,
  name: 'Secondary Trunk',
  kind: 'sip_trunk',
  mode: 'a',
  authMethod: 'credentials',
  providerHost: 'sip.secondary.example',
  providerPort: 5060,
  authUsername: 'sec-user',
  numbers: [],
  remoteExtensionRanges: [],
  outboundFormat: null,
  callerId: null,
  maxConcurrent: 5,
  state: 'connected',
  stateDetail: null,
  lastTestedAt: '2026-12-01T10:00:00Z',
  isDefaultOutbound: false,
}

const MODE_B_GATEWAY: TelephonyLine = {
  id: 2,
  name: 'Office FXO',
  kind: 'analog_gateway',
  mode: 'b',
  authMethod: 'credentials',
  providerHost: null,
  providerPort: 5060,
  authUsername: 'gw-old',
  numbers: [],
  remoteExtensionRanges: [],
  outboundFormat: null,
  callerId: null,
  maxConcurrent: 2,
  state: 'untested',
  stateDetail: null,
  lastTestedAt: null,
  isDefaultOutbound: false,
}

const ROTATED_PROVISIONING: TelephonyLineProvisioning = {
  deviceUsername: 'gw-rotated-2',
  devicePassword: 'fresh-one-time-password',
  sipHost: 'acme.pbx.liwan.test',
  sipPort: 5060,
}

let stateBag = new Map<string, Vue.Ref<unknown>>()
let currentMe = Vue.ref<SessionIdentity | null>(USER_A_CO1)

function resetNuxtGlobals(meValue: SessionIdentity | null = USER_A_CO1) {
  stateBag = new Map()
  currentMe = Vue.ref<SessionIdentity | null>(meValue)
  vi.stubGlobal('useState', <T>(key: string, init: () => T) => {
    if (!stateBag.has(key)) stateBag.set(key, Vue.ref(init()))
    return stateBag.get(key) as Vue.Ref<T>
  })
  vi.stubGlobal('useMe', () => ({ me: currentMe }))
}

function fakeVueQuery() {
  const entries = new Map<string, { data: Vue.Ref<unknown>; error: Vue.Ref<unknown>; isPending: Vue.Ref<boolean>; run: () => Promise<void> }>()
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
        entry.isPending.value = false
      }
    }
    const enabled = options.enabled ? options.enabled.value : true
    const entry = { data: Vue.ref<unknown>(undefined), error: Vue.ref<unknown>(null), isPending: Vue.ref(enabled), run }
    entries.set(k, entry)
    if (enabled) void run()
    return { ...entry, refetch: async () => { await run(); return { isError: entry.error.value !== null } } }
  }
  const getQueryData = vi.fn((key: unknown) => entries.get(keyOf(key))?.data.value)
  const setQueryData = vi.fn((key: unknown, next: unknown) => {
    const entry = entries.get(keyOf(key))
    if (entry) entry.data.value = typeof next === 'function' ? next(entry.data.value) : next
  })
  return { useQuery, useQueryClient: () => ({ getQueryData, setQueryData }), getQueryData, setQueryData }
}

function evalSfc(code: string, modules: Record<string, unknown>, globals: Record<string, unknown>): Vue.Component {
  const require = (specifier: string) => {
    if (specifier in modules) return modules[specifier]
    throw new Error(`Unexpected import ${specifier}`)
  }
  const exports: { default?: Vue.Component } = {}
  new Function('require', 'exports', ...Object.keys(globals), code)(require, exports, ...Object.values(globals))
  return exports.default!
}

const settle = async (screen: { errors: unknown[] }) => {
  for (let round = 0; round < 4; round++) { await new Promise(resolve => setTimeout(resolve)); await Vue.nextTick() }
  expect(screen.errors).toEqual([])
}

function loadEditPage(options: {
  idParam: string
  canManage?: boolean
  $api: ReturnType<typeof vi.fn>
}) {
  const query = fakeVueQuery()
  const toast = { add: vi.fn() }
  const navigateTo = vi.fn(async () => {})
  const hydrated = Vue.ref(true)
  const baseGlobals = {
    ref: Vue.ref, computed: Vue.computed, watch: Vue.watch, onBeforeUnmount: Vue.onBeforeUnmount,
    useI18n: () => ({ t: (key: string) => key }),
    useHydrated: () => hydrated,
    useApi: () => ({ $api: options.$api }),
    useMe: () => ({ me: currentMe }),
    useAccess: () => ({ can: (cap: string) => cap === 'telephony.manage' && (options.canManage ?? true) }),
    useRoute: () => ({ params: { id: options.idParam } }),
    useToast: () => toast,
    navigateTo,
  }
  const banner = evalSfc(compiledBanner, { vue: Vue }, baseGlobals)
  const formStub = Vue.defineComponent({
    props: ['line', 'backTo'],
    emits: ['saved'],
    setup(props) {
      return () => Vue.h('div', { 'data-testid': 'line-form-stub', 'data-line-id': props.line?.id })
    },
  })
  const page = evalSfc(compiledEditPage, {
    vue: Vue,
    '@tanstack/vue-query': query,
    '@liwan/contracts': { TelephonyLineDeleteSchema, TelephonyLineListSchema, TelephonyLineSchema, TelephonyLineWriteSchema },
    '@liwan/ui/app/utils/pageHeaderTag': { statusTag },
    '@/components/telephony/callPresentation': { callTime },
    '@/components/telephony/TelephonyLineForm.vue': formStub,
    '@/components/telephony/TelephonyProvisioningBanner.vue': banner,
    '@/composables/telephony/linePresentation': linePresentation,
    '@/composables/telephony/useTelephonyProvisioning': { useTelephonyProvisioning },
    '@/composables/useApi': { ApiError },
  }, baseGlobals)

  const app = renderer.createApp({ render: () => Vue.h(page) })
  const errors: unknown[] = []
  app.config.errorHandler = (error: unknown) => { errors.push(error) }
  app.component('SharedSettingsPage', Vue.defineComponent({ setup(_, { slots }) { return () => Vue.h('div', { 'data-testid': 'settings-page' }, slots.default?.()) } }))
  app.component('SharedPageHeader', Vue.defineComponent({
    props: ['title', 'tags', 'backTo'],
    setup(props) { return () => Vue.h('header', { 'data-testid': 'page-header', 'data-title': props.title, 'data-back': props.backTo }) },
  }))
  app.component('SharedForbiddenState', Vue.defineComponent({ setup() { return () => Vue.h('div', { 'data-testid': 'forbidden' }) } }))
  app.component('SharedPageState', Vue.defineComponent({
    props: ['loading', 'error'],
    setup(props, { slots }) {
      return () => props.loading ? Vue.h('div', { 'data-testid': 'loading' })
        : props.error ? Vue.h('div', { 'data-testid': 'page-error', 'data-status': props.error?.status ?? '' })
          : Vue.h('div', { 'data-testid': 'content' }, slots.default?.())
    },
  }))
  app.component('SharedRecordSection', Vue.defineComponent({
    inheritAttrs: false,
    props: ['title'],
    setup(_props, { slots, attrs }) { return () => Vue.h('section', attrs, slots.default?.()) },
  }))
  app.component('SharedSubCard', Vue.defineComponent({
    inheritAttrs: false,
    setup(_props, { slots, attrs }) { return () => Vue.h('div', attrs, slots.default?.()) },
  }))
  app.component('SharedStatusBadge', Vue.defineComponent({
    inheritAttrs: false,
    props: ['tone', 'label'],
    setup(props, { attrs }) { return () => Vue.h('span', { ...attrs, 'data-tone': props.tone }, props.label) },
  }))
  app.component('SharedInlineConfirm', Vue.defineComponent({
    props: ['title', 'description', 'confirmLabel', 'pending'],
    emits: ['confirm', 'cancel'],
    setup(props, { emit }) {
      return () => Vue.h('div', { 'data-testid': 'inline-confirm', 'data-title': props.title }, [
        Vue.h('button', { type: 'button', 'data-testid': 'inline-confirm-cancel', onClick: () => emit('cancel') }, 'cancel'),
        Vue.h('button', { type: 'button', 'data-testid': 'inline-confirm-action', onClick: () => emit('confirm') }, props.confirmLabel),
      ])
    },
  }))
  app.component('UBadge', Vue.defineComponent({ setup(_, { slots }) { return () => Vue.h('span', null, slots.default?.()) } }))
  app.component('UAlert', Vue.defineComponent({
    inheritAttrs: false,
    props: ['description'],
    setup(props, { attrs }) { return () => Vue.h('div', { ...attrs, role: 'alert' }, props.description || '') },
  }))
  app.component('UButton', Vue.defineComponent({
    inheritAttrs: false,
    props: ['disabled', 'loading', 'label'],
    setup(props, { slots, attrs }) { return () => Vue.h('button', { ...attrs, disabled: props.disabled }, slots.default?.() ?? props.label) },
  }))

  const root = node()
  app.mount(root)
  return { app, root, errors, toast, navigateTo, setQueryData: query.setQueryData }
}

function loadSettingsPage(initialPath: string, hoursPlanned = true, options: { hasAppointments?: boolean; activeTab?: string } = {}) {
  const route = Vue.reactive({ path: initialPath })
  const activeTab = Vue.ref(options.activeTab ?? 'telephony')
  const visiblePages = options.hasAppointments === false ? ['telephony'] : ['telephony', 'appointments']
  const globals = {
    computed: Vue.computed,
    useRoute: () => route,
    useI18n: () => ({ t: (key: string) => key }),
    useAccess: () => ({ can: () => true }),
    useMe: () => ({ me: Vue.ref({}) }),
    useSettingsDomain: () => ({
      title: Vue.computed(() => visiblePages.length > 1 ? 'settings.domains.telephony-appointments.title' : 'telephony.title'),
      description: Vue.computed(() => 'settings.domains.telephony-appointments.description'),
      hasPage: (id: string) => visiblePages.includes(id),
      pageTarget: (id: string) => `/settings/apps/${id}`,
      buildTabs: (defs: Array<{ id: string; labelKey: string; to: unknown; visible: boolean; active: boolean }>) => {
        const visible = defs.filter(def => def.visible)
        return visible.length < 2 ? [] : visible.map(def => ({ key: `settings-domain-tab-${def.id}`, label: def.labelKey, to: def.to, active: def.active }))
      },
    }),
    useSettingsPage: () => ({
      parts: Vue.ref([{ id: 'lines' }, { id: 'extensions' }, { id: 'ivr' }, { id: 'recording' }, { id: 'queues' }]),
      shows: (part: string) => part !== 'businessHours' || hoursPlanned,
      activeTab,
    }),
  }
  const stub = (testId: string) => Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs }) { return () => Vue.h('div', { 'data-testid': testId, 'data-withdrawn': 'withdrawn' in attrs }) } })
  const page = evalSfc(compiledSettingsPage, {
    vue: Vue,
    '@/modules/registry': { hasFeature: () => false },
    '@/components/telephony/TelephonyBusinessHoursSettingsCard.vue': stub('business-hours-card-stub'),
    '@/components/telephony/TelephonyBreakReasonsCard.vue': stub('break-reasons-card-stub'),
    '@/components/telephony/TelephonyLinesCard.vue': stub('lines-card-stub'),
    '@/components/telephony/TelephonyQueueSettingsCard.vue': stub('queue-settings-card-stub'),
    '@/components/telephony/TelephonyQueuesCard.vue': stub('queues-card-stub'),
    '@/components/telephony/TelephonyExtensionsCard.vue': stub('extensions-card-stub'),
    '@/components/telephony/TelephonyRecordingSettingsCard.vue': stub('recording-card-stub'),
  }, globals)

  const app = renderer.createApp({ render: () => Vue.h(page) })
  const errors: unknown[] = []
  app.config.errorHandler = (error: unknown) => { errors.push(error) }
  app.component('SharedSettingsPage', Vue.defineComponent({ setup(_, { slots }) { return () => Vue.h('div', { 'data-testid': 'settings-shell' }, slots.default?.()) } }))
  app.component('SharedPageHeader', Vue.defineComponent({ props: ['title', 'description'], setup(props) { return () => Vue.h('h1', { 'data-testid': 'page-header', 'data-description': props.description ?? '' }, props.title) } }))
  app.component('SharedRouteTabs', Vue.defineComponent({
    props: ['items', 'ariaLabel'],
    setup(props) {
      return () => Vue.h('nav', {
        'data-testid': 'domain-tabs',
        'data-tabs': (props.items as Array<{ key: string; active: boolean }>).map(item => `${item.key}:${item.active}`).join(','),
      })
    },
  }))
  app.component('SharedSettingsNavList', Vue.defineComponent({ setup(_, { slots }) { return () => Vue.h('section', { 'data-testid': 'nav-list' }, slots.default?.()) } }))
  app.component('SharedSettingsNavRow', Vue.defineComponent({
    inheritAttrs: false,
    props: ['id', 'to', 'icon', 'tint', 'label', 'summary', 'testId'],
    setup(props) {
      return () => Vue.h('a', {
        id: props.id,
        href: props.to,
        'data-testid': props.testId ?? 'nav-row',
        'data-icon': props.icon,
        'data-tint': props.tint,
        'data-label': props.label,
        'data-summary': props.summary,
      })
    },
  }))
  app.component('SharedForbiddenState', stub('forbidden-stub'))
  app.component('NuxtPage', Vue.defineComponent({ setup() { return () => Vue.h('div', { 'data-testid': 'nuxt-page' }) } }))
  const root = node()
  app.mount(root)
  return { app, root, route, activeTab, errors }
}

describe('useTelephonyProvisioning session and company scoping', () => {
  beforeEach(() => {
    resetNuxtGlobals()
  })

  it('clears plaintext credentials immediately on company switch, user switch, or sign-out', () => {
    const scope = Vue.effectScope()
    const prov = scope.run(() => useTelephonyProvisioning())!

    prov.setProvisioning({
      userId: USER_A_CO1.id,
      companyId: USER_A_CO1.company.id,
      lineId: 2,
      lineName: 'Office FXO',
      provisioning: ROTATED_PROVISIONING,
    })
    expect(prov.provisioning.value?.provisioning.devicePassword).toBe('fresh-one-time-password')

    // Switching company clears immediately
    currentMe.value = USER_A_CO2
    expect(prov.provisioning.value).toBeNull()
    expect(stateBag.get('telephony-provisioning')?.value).toBeNull()

    // Re-set for company 2, then switch user -> clears immediately
    prov.setProvisioning({
      userId: USER_A_CO2.id,
      companyId: USER_A_CO2.company.id,
      lineId: 2,
      lineName: 'Office FXO',
      provisioning: ROTATED_PROVISIONING,
    })
    expect(prov.provisioning.value).not.toBeNull()
    currentMe.value = USER_B_CO1
    expect(prov.provisioning.value).toBeNull()

    // Re-set for user B, then sign out -> clears immediately
    prov.setProvisioning({
      userId: USER_B_CO1.id,
      companyId: USER_B_CO1.company.id,
      lineId: 2,
      lineName: 'Office FXO',
      provisioning: ROTATED_PROVISIONING,
    })
    expect(prov.provisioning.value).not.toBeNull()
    currentMe.value = null
    expect(prov.provisioning.value).toBeNull()

    // Attempting to store credentials for a different company/user is refused
    currentMe.value = USER_A_CO1
    prov.setProvisioning({
      userId: USER_A_CO2.id,
      companyId: USER_A_CO2.company.id,
      lineId: 2,
      lineName: 'Stale Company',
      provisioning: ROTATED_PROVISIONING,
    })
    expect(prov.provisioning.value).toBeNull()
    scope.stop()
  })
})

describe('the telephony line edit page', () => {
  beforeEach(() => {
    resetNuxtGlobals()
  })

  it('runs live test, surfaces test errors, and sets default outbound when connected', async () => {
    const $api = vi.fn(async (path: string, options: { method?: string; body?: unknown }) => {
      if (path === '/api/v1/telephony/lines' && !options.method) {
        return { items: [CONNECTED_NON_DEFAULT_TRUNK], total: 1 }
      }
      if (path === '/api/v1/telephony/lines/1/test' && options.method === 'POST') {
        return { ...CONNECTED_NON_DEFAULT_TRUNK, stateDetail: 'OK 200' } satisfies TelephonyLine
      }
      if (path === '/api/v1/telephony/lines/1' && options.method === 'PATCH') {
        return { ...CONNECTED_NON_DEFAULT_TRUNK, isDefaultOutbound: true, provisioning: null } satisfies TelephonyLineWrite
      }
      throw new Error(`Unexpected call ${path}`)
    })
    const screen = loadEditPage({ idParam: '1', $api })
    await settle(screen)

    // Mode `a` hides credential rotation, shows set-default because state === 'connected' && !isDefaultOutbound
    expect(byTestId(screen.root, 'telephony-line-rotate')).toBeUndefined()
    expect(byTestId(screen.root, 'telephony-line-set-default')).toBeTruthy()

    // Run live test
    byTestId(screen.root, 'telephony-line-edit-test')!.props.onClick()
    await settle(screen)
    expect($api).toHaveBeenCalledWith('/api/v1/telephony/lines/1/test', { method: 'POST', schema: TelephonyLineSchema })
    expect(text(byTestId(screen.root, 'telephony-line-status-detail')!)).toContain('OK 200')

    // Test failure shows action error alert
    $api.mockRejectedValueOnce(new ApiError(502, 'agent_error', 'SIP timeout'))
    byTestId(screen.root, 'telephony-line-edit-test')!.props.onClick()
    await settle(screen)
    expect(text(byTestId(screen.root, 'telephony-line-action-error')!)).toContain('SIP timeout')

    // Set default outbound
    byTestId(screen.root, 'telephony-line-set-default')!.props.onClick()
    await settle(screen)
    expect($api).toHaveBeenCalledWith('/api/v1/telephony/lines/1', {
      method: 'PATCH',
      body: { isDefaultOutbound: true },
      schema: TelephonyLineWriteSchema,
    })
    expect(byTestId(screen.root, 'telephony-line-set-default')).toBeUndefined()
    screen.app.unmount()
  })

  it('rotates mode b gateway credentials and deletes a line with inline confirmation', async () => {
    const $api = vi.fn(async (path: string, options: { method?: string }) => {
      if (path === '/api/v1/telephony/lines' && !options.method) {
        return { items: [MODE_B_GATEWAY], total: 1 }
      }
      if (path === '/api/v1/telephony/lines/2/rotate-credentials' && options.method === 'POST') {
        return { ...MODE_B_GATEWAY, authUsername: 'gw-rotated-2', provisioning: ROTATED_PROVISIONING } satisfies TelephonyLineWrite
      }
      if (path === '/api/v1/telephony/lines/2' && options.method === 'DELETE') {
        return { deleted: true, id: 2 }
      }
      throw new Error(`Unexpected call ${path}`)
    })
    const screen = loadEditPage({ idParam: '2', $api })
    await settle(screen)

    expect(byTestId(screen.root, 'telephony-line-set-default')).toBeUndefined()
    byTestId(screen.root, 'telephony-line-rotate')!.props.onClick()
    await settle(screen)
    expect($api).toHaveBeenCalledWith('/api/v1/telephony/lines/2/rotate-credentials', {
      method: 'POST',
      schema: TelephonyLineWriteSchema,
    })
    expect(text(byTestId(screen.root, 'telephony-provisioning-devicePassword')!)).toBe('fresh-one-time-password')

    // Open inline delete confirm and confirm deletion
    byTestId(screen.root, 'telephony-line-delete')!.props.onClick()
    await Vue.nextTick()
    expect(byTestId(screen.root, 'inline-confirm')).toBeTruthy()
    byTestId(screen.root, 'inline-confirm-action')!.props.onClick()
    await settle(screen)

    expect($api).toHaveBeenCalledWith('/api/v1/telephony/lines/2', {
      method: 'DELETE',
      schema: TelephonyLineDeleteSchema,
    })
    expect(useTelephonyProvisioning().provisioning.value).toBeNull()
    expect(screen.navigateTo).toHaveBeenCalledWith('/settings/apps/telephony#lines', { replace: true })
    screen.app.unmount()
  })

  it('shows 404 on invalid or missing line ID and forbidden state when the user lacks telephony.manage', async () => {
    const invalidId = loadEditPage({ idParam: 'not-a-number', $api: vi.fn() })
    await settle(invalidId)
    expect(byTestId(invalidId.root, 'page-error')?.props['data-status']).toBe(404)
    invalidId.app.unmount()

    const missing = loadEditPage({ idParam: '999', $api: vi.fn(async () => ({ items: [CONNECTED_NON_DEFAULT_TRUNK], total: 1 })) })
    await settle(missing)
    expect(byTestId(missing.root, 'page-error')?.props['data-status']).toBe(404)
    missing.app.unmount()

    const forbidden = loadEditPage({ idParam: '1', canManage: false, $api: vi.fn() })
    await settle(forbidden)
    expect(byTestId(forbidden.root, 'forbidden')).toBeTruthy()
    forbidden.app.unmount()
  })
})

describe('the telephony settings wrapper page routing', () => {
  it('keeps the settings shell mounted for /lines/new and switches to a full sub-page for /lines/1/edit', async () => {
    const screen = loadSettingsPage('/settings/apps/telephony/lines/new')
    await Vue.nextTick()
    expect(byTestId(screen.root, 'settings-shell')).toBeTruthy()
    expect(byTestId(screen.root, 'lines-card-stub')).toBeTruthy()
    expect(byTestId(screen.root, 'nuxt-page')).toBeTruthy()

    screen.route.path = '/settings/apps/telephony/lines/1/edit'
    await Vue.nextTick()
    expect(byTestId(screen.root, 'settings-shell')).toBeUndefined()
    expect(byTestId(screen.root, 'nuxt-page')).toBeTruthy()

    screen.route.path = '/settings/apps/telephony/queues/new'
    await Vue.nextTick()
    expect(byTestId(screen.root, 'queues-card-stub')).toBeTruthy()

    screen.route.path = '/settings/apps/telephony/queues/8/edit'
    await Vue.nextTick()
    expect(byTestId(screen.root, 'settings-shell')).toBeUndefined()

    screen.route.path = '/settings/apps/telephony'
    await Vue.nextTick()
    expect(byTestId(screen.root, 'settings-shell')).toBeTruthy()
    expect(byTestId(screen.root, 'nuxt-page')).toBeTruthy()
    screen.app.unmount()
  })

  it('renders the business-hours card as withdrawn only when the feature is gone and the user manages telephony', async () => {
    const planned = loadSettingsPage('/settings/apps/telephony')
    await Vue.nextTick()
    expect(byTestId(planned.root, 'business-hours-card-stub')?.props['data-withdrawn']).toBe(false)
    planned.app.unmount()

    const withdrawn = loadSettingsPage('/settings/apps/telephony', false)
    await Vue.nextTick()
    expect(byTestId(withdrawn.root, 'business-hours-card-stub')?.props['data-withdrawn']).toBe(true)
    withdrawn.app.unmount()
  })

  it('renders domain tabs (with and without appointments) and replaces the IVR section with SharedSettingsNavRow', async () => {
    const paired = loadSettingsPage('/settings/apps/telephony')
    await Vue.nextTick()
    expect(paired.errors).toEqual([])
    expect(byTestId(paired.root, 'domain-tabs')?.props['data-tabs']).toBe(
      'settings-domain-tab-telephony:true,settings-domain-tab-appointments:false,settings-domain-tab-settings:false',
    )
    const ivr = byTestId(paired.root, 'telephony-ivr-row')
    expect(ivr?.props.id).toBe('ivr')
    expect(ivr?.props.href).toBe('/settings/apps/telephony/ivr')
    expect(ivr?.props['data-icon']).toBe('i-lucide-workflow')
    expect(ivr?.props['data-tint']).toBe('violet')
    expect(ivr?.props['data-label']).toBe('telephony.ivr.title')
    expect(ivr?.props['data-summary']).toBe('telephony.ivr.entryHint')

    expect(byTestId(paired.root, 'settings-panel-telephony')?.style.display).toBeFalsy()
    expect(byTestId(paired.root, 'settings-panel-settings')?.style.display).toBe('none')

    paired.activeTab.value = 'settings'
    await Vue.nextTick()
    expect(byTestId(paired.root, 'domain-tabs')?.props['data-tabs']).toBe(
      'settings-domain-tab-telephony:false,settings-domain-tab-appointments:false,settings-domain-tab-settings:true',
    )
    expect(byTestId(paired.root, 'settings-panel-telephony')?.style.display).toBe('none')
    expect(byTestId(paired.root, 'settings-panel-settings')?.style.display).toBeFalsy()
    paired.app.unmount()

    const telephonyOnly = loadSettingsPage('/settings/apps/telephony', true, { hasAppointments: false })
    await Vue.nextTick()
    expect(byTestId(telephonyOnly.root, 'domain-tabs')?.props['data-tabs']).toBe(
      'settings-domain-tab-telephony:true,settings-domain-tab-settings:false',
    )
    telephonyOnly.app.unmount()
  })
})
