import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as contracts from '@liwan/contracts'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../composables/useApi'
import { useSettingsForm } from '../../../composables/settings/useSettingsForm'
import { canReachPath } from '../../../utils/accessPolicy'
import manifest from '../../../modules/telephony/manifest'

type Node = { type: string; children: Node[]; parent: Node | null; props: Record<string, any>; text: string }
const node = (type = 'root', text = ''): Node => ({ type, text, children: [], parent: null, props: {} })
const renderer = Vue.createRenderer<Node, Node>({
  patchProp: (el, key, _old, value) => { el.props[key] = value },
  insert(child, parent, anchor) { if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1); child.parent = parent; const index = anchor ? parent.children.indexOf(anchor) : -1; parent.children.splice(index < 0 ? parent.children.length : index, 0, child) },
  remove(child) { if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1); child.parent = null },
  createElement: type => node(type), createText: text => node('text', text), createComment: () => node('comment'),
  setText: (el, text) => { el.text = text }, setElementText: (el, text) => { el.text = text; el.children = [] },
  parentNode: el => el.parent, nextSibling: el => el.parent?.children[el.parent.children.indexOf(el) + 1] ?? null,
})
const all = (root: Node): Node[] => [root, ...root.children.flatMap(all)]
const field = (root: Node, id: string) => all(root).find(el => el.props['data-testid'] === id)!
const stored = () => ({ extension: { id: 10, number: '1001', userName: 'أحمد' }, doNotDisturb: false, ringSeconds: 20, dndDestination: null, noAnswerDestination: null, pending: false, extensions: [{ id: 11, number: '1002', userName: 'نورة' }], queues: [{ id: 8, number: '6000', name: 'الدعم' }] })
const settle = async () => { for (let i = 0; i < 3; i++) { await new Promise(resolve => setTimeout(resolve)); await Vue.nextTick() } }

async function mount(options: { hydrated?: boolean; canEdit?: boolean; unassigned?: boolean; pending?: boolean } = {}) {
  const source = Vue.ref<ReturnType<typeof stored>>()
  const error = Vue.ref<unknown>(null)
  const loading = Vue.ref(true)
  const hydrated = Vue.ref(options.hydrated ?? true)
  const $api = vi.fn(async (_path: string, request: { method?: string; body?: object }) => {
    if (request.method === 'PATCH') return { ...stored(), ...request.body, pending: true }
    if (options.unassigned) return null
    return { ...stored(), pending: options.pending ?? false }
  })
  const globals = { ref: Vue.ref, computed: Vue.computed, useApi: () => ({ $api }), useHydrated: () => hydrated, useI18n: () => ({ t: (key: string) => key }) }
  vi.stubGlobal('useI18n', globals.useI18n)
  const filename = new URL('../../../components/telephony/TelephonyMyRoutingCard.vue', import.meta.url).pathname
  const code = ts.transpileModule(compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'routing', inlineTemplate: true }).content, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true } }).outputText
  const modules: Record<string, unknown> = {
    vue: Vue, '@liwan/contracts': contracts, '@/composables/useApi': { ApiError }, '@/composables/settings/useSettingsForm': { useSettingsForm },
    '@tanstack/vue-query': {
      useQuery: (query: { queryFn: (context: { signal: undefined }) => Promise<ReturnType<typeof stored>> }) => {
        const refetch = async () => { try { source.value = await query.queryFn({ signal: undefined }); error.value = null } catch (e) { error.value = e } finally { loading.value = false }; return { data: source.value, error: error.value, isError: !!error.value } }
        void refetch(); return { data: source, error, isLoading: loading, isError: Vue.computed(() => !!error.value), isFetching: Vue.ref(false), refetch }
      },
      useQueryClient: () => ({ setQueryData: (_key: unknown, value: ReturnType<typeof stored>) => { source.value = value } }),
    },
  }
  const exports: { default?: Vue.Component } = {}
  new Function('require', 'exports', ...Object.keys(globals), code)((name: string) => { if (!(name in modules)) throw new Error(`Unexpected ${name}`); return modules[name] }, exports, ...Object.values(globals))
  const app = renderer.createApp({ render: () => Vue.h(exports.default!, { canEdit: options.canEdit ?? true }) })
  const container = Vue.defineComponent({ setup(_, { slots, attrs }) { return () => Vue.h('div', attrs, slots.default?.()) } })
  for (const name of ['SharedSettingRow', 'UFormField', 'SharedRecordSection', 'SharedSubCard', 'SharedEmptyState', 'SharedForbiddenState', 'UAlert', 'SharedStatusBadge']) app.component(name, container)
  app.component('SharedSettingsCard', Vue.defineComponent({ props: ['dirty', 'message', 'canEdit'], setup(props, { slots, attrs }) { return () => Vue.h('div', { ...attrs, 'data-dirty': props.dirty, 'data-message': props.message }, [slots.default?.(), Vue.h('button', { 'data-testid': 'save', onClick: () => (attrs.onSave as (() => void))?.() })]) } }))
  app.component('SharedPageState', Vue.defineComponent({ props: ['loading', 'error'], setup(props, { slots }) { return () => props.loading || props.error ? Vue.h('div') : Vue.h('div', null, slots.default?.()) } }))
  const input = Vue.defineComponent({ props: ['modelValue', 'disabled', 'items'], emits: ['update:modelValue'], setup(props, { attrs, emit }) { return () => Vue.h('input', { ...attrs, value: props.modelValue, disabled: props.disabled, items: props.items, onInput: (value: unknown) => emit('update:modelValue', value) }) } })
  for (const name of ['USwitch', 'USelect', 'UInput']) app.component(name, input)
  app.component('UButton', container)
  const errors: unknown[] = []; app.config.errorHandler = e => errors.push(e)
  const root = node(); app.mount(root); await settle(); expect(errors).toEqual([])
  return { app, root, $api, source, error, hydrated }
}

describe('personal call routing', () => {
  it('starts with calls enabled, no redirects and only the allowed internal destinations', async () => {
    const screen = await mount()
    expect(field(screen.root, 'routing-dnd').props.value).toBe(false)
    expect(field(screen.root, 'routing-dnd-destination').props.value).toBe('none')
    expect(field(screen.root, 'routing-no-answer-destination').props.items.map((item: { value: string }) => item.value)).toEqual(['none', 'extension:11', 'queue:8'])
    expect(field(screen.root, 'routing-ring-seconds')).toBeUndefined()
    expect(field(screen.root, 'routing-card').props['data-dirty']).toBe(false)
    screen.app.unmount()
  })

  it('saves distinct DND and no-answer destinations and waits for synchronization', async () => {
    const screen = await mount()
    field(screen.root, 'routing-dnd').props.onInput(true)
    field(screen.root, 'routing-dnd-destination').props.onInput('extension:11')
    field(screen.root, 'routing-no-answer-destination').props.onInput('queue:8'); await Vue.nextTick()
    field(screen.root, 'routing-ring-seconds').props.onInput(35); await Vue.nextTick()
    expect(field(screen.root, 'routing-ring-seconds').props.value).toBe('35')
    field(screen.root, 'save').props.onClick(); await settle()
    expect(screen.$api).toHaveBeenCalledWith('/api/v1/telephony/my-routing', expect.objectContaining({ method: 'PATCH', body: { doNotDisturb: true, ringSeconds: 35, dndDestination: { type: 'extension', id: 11 }, noAnswerDestination: { type: 'queue', id: 8 } } }))
    expect(field(screen.root, 'routing-pending')).toBeTruthy()
    expect(field(screen.root, 'routing-card').props['data-dirty']).toBe(false)
    screen.source.value = { ...screen.source.value!, pending: false }; await Vue.nextTick()
    expect(field(screen.root, 'routing-synced')).toBeTruthy()
    screen.app.unmount()
  })

  it('rejects unavailable targets and invalid timeout without sending', async () => {
    const screen = await mount()
    field(screen.root, 'routing-no-answer-destination').props.onInput('extension:999'); await Vue.nextTick()
    field(screen.root, 'save').props.onClick(); await settle()
    expect(screen.$api.mock.calls.some(([, req]) => req.method === 'PATCH')).toBe(false)
    expect(field(screen.root, 'routing-card').props['data-message']).toBe('telephony.routing.invalid')
    field(screen.root, 'routing-no-answer-destination').props.onInput('queue:8'); await Vue.nextTick()
    field(screen.root, 'routing-ring-seconds').props.onInput('61'); await Vue.nextTick()
    field(screen.root, 'save').props.onClick(); await settle()
    expect(screen.$api.mock.calls.some(([, req]) => req.method === 'PATCH')).toBe(false)
    screen.app.unmount()
  })

  it('retains edits on refusal and blocks future writes after permission is revoked', async () => {
    const screen = await mount()
    field(screen.root, 'routing-dnd').props.onInput(true); await Vue.nextTick()
    screen.$api.mockRejectedValueOnce(new ApiError(403, 'forbidden', 'Access revoked'))
    field(screen.root, 'save').props.onClick(); await settle()
    expect(field(screen.root, 'routing-card').props['data-message']).toBe('Access revoked')
    expect(field(screen.root, 'routing-dnd').props.value).toBe(true)
    expect(field(screen.root, 'routing-dnd').props.disabled).toBe(true)
    field(screen.root, 'save').props.onClick(); await settle()
    expect(screen.$api.mock.calls.filter(([, req]) => req.method === 'PATCH')).toHaveLength(1)
    screen.app.unmount()
  })

  it('keeps controls disabled until hydration and shows explicit unassigned/denied states', async () => {
    const screen = await mount({ hydrated: false })
    expect(field(screen.root, 'routing-dnd').props.disabled).toBe(true)
    screen.hydrated.value = true; await Vue.nextTick()
    expect(field(screen.root, 'routing-dnd').props.disabled).toBe(false)
    screen.app.unmount()
    const missing = await mount({ unassigned: true })
    expect(field(missing.root, 'routing-unassigned')).toBeTruthy()
    expect(field(missing.root, 'routing-dnd')).toBeUndefined()
    missing.app.unmount()
    const reader = await mount({ canEdit: false })
    expect(field(reader.root, 'routing-forbidden')).toBeUndefined()
    expect(field(reader.root, 'routing-dnd').props.disabled).toBe(true)
    reader.error.value = new ApiError(403, 'forbidden', 'Refused'); await Vue.nextTick()
    expect(field(reader.root, 'routing-forbidden')).toBeTruthy()
    expect(field(reader.root, 'routing-dnd')).toBeUndefined()
    reader.app.unmount()
  })

  it('does not label stale data synchronized after a refresh failure', async () => {
    const screen = await mount({ pending: true })
    screen.source.value = { ...screen.source.value!, pending: false }
    screen.error.value = new ApiError(500, 'server_error', 'Unavailable'); await Vue.nextTick()
    expect(field(screen.root, 'routing-refresh-failed')).toBeTruthy()
    expect(field(screen.root, 'routing-synced')).toBeUndefined()
    screen.app.unmount()
  })
})

describe('routing navigation', () => {
  it('is discoverable by employees without management or queues permission', () => {
    const identity = { capabilities: ['telephony.use'], platform: { readable_features: ['telephony.enabled'], writable_features: ['telephony.enabled'] } }
    expect(canReachPath(identity, '/calls/routing')).toBe(true)
    expect(canReachPath({ ...identity, capabilities: [] }, '/calls/routing')).toBe(false)
    expect(manifest.nav?.find(item => item.to === '/calls/routing')?.capability).toBe('telephony.use')
    expect(manifest.isNavActive?.('/calls/routing', '/calls')).toBe(false)
  })
})


describe('routing page return link', () => {
  it('preserves call filters and pagination, uses Calls for a direct link and refuses outside URLs', async () => {
    const { safeReturnTo } = await import('@liwan/ui/app/utils/safeReturnTo')
    const filename = new URL('../routing.vue', import.meta.url).pathname
    const code = ts.transpileModule(compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'routing-page', inlineTemplate: true }).content, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true } }).outputText
    for (const [returnTo, expected, demo = false] of [['/calls?direction=in&queueId=8&offset=25', '/calls?direction=in&queueId=8&offset=25', false], [undefined, '/calls', false], ['https://example.com', '/calls', false], [undefined, '/calls', true]] as const) {
      const exports: { default?: Vue.Component } = {}
      new Function('require', 'exports', 'computed', 'useI18n', 'useAccess', 'useRoute', 'useMe', code)((name: string) => {
        if (name === 'vue') return Vue
        if (name === '@liwan/ui/app/utils/safeReturnTo') return { safeReturnTo }
        if (name === '@/components/telephony/TelephonyMyRoutingCard.vue') return { __esModule: true, default: Vue.defineComponent({ props: ['canEdit'], setup: props => () => Vue.h('div', { 'data-testid': 'routing-card', 'data-can-edit': props.canEdit }) }) }
        throw new Error(`Unexpected ${name}`)
      }, exports, Vue.computed, () => ({ t: (key: string) => key }), () => ({ can: () => true }), () => ({ query: { returnTo } }), () => ({ me: Vue.ref({ platform: { is_demo: demo } }) }))
      const app = renderer.createApp(exports.default!)
      app.component('SharedSettingsPage', Vue.defineComponent({ setup(_, { slots }) { return () => Vue.h('div', null, slots.default?.()) } }))
      app.component('SharedPageHeader', Vue.defineComponent({ props: ['backTo'], setup(props) { return () => Vue.h('a', { 'data-testid': 'back', href: props.backTo }) } }))
      const root = node(); app.mount(root)
      expect(field(root, 'back').props.href).toBe(expected)
      expect(field(root, 'routing-card').props['data-can-edit']).toBe(!demo)
      app.unmount()
    }
  })
})
