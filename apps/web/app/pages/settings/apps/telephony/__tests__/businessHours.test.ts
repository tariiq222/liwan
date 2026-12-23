import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as contracts from '@liwan/contracts'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { businessHoursDraft, businessHoursWrite } from '../../../../../composables/telephony/businessHoursDraft'

type HostNode = { type: string; children: HostNode[]; parent: HostNode | null; props: Record<string, any>; text: string }
const node = (type = 'root', text = ''): HostNode => ({ type, text, children: [], parent: null, props: {} })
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
const byTestId = (root: HostNode, id: string) => all(root).find(el => el.props['data-testid'] === id)


function compileFields() {
  const filename = new URL('../../../../../components/telephony/TelephonyBusinessHoursFields.vue', import.meta.url).pathname
  const code = ts.transpileModule(compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'business-hours', inlineTemplate: true }).content, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true } }).outputText
  const exports: { default?: Vue.Component } = {}
  new Function('require', 'exports', 'computed', 'useI18n', code)((name: string) => {
    if (name === 'vue') return Vue
    if (name === './TelephonyDestinationField.vue') return Vue.defineComponent({ render: () => Vue.h('div') })
    throw new Error(`Unexpected import ${name}`)
  }, exports, Vue.computed, () => ({ t: (key: string) => key }))
  return exports.default!
}

function mountFields(hydrated = true) {
  const value = Vue.ref(businessHoursDraft({ timezone: 'Asia/Riyadh', weekly: [{ day: 0, startMinute: 540, endMinute: 720 }], exceptions: [{ date: '2026-12-25', windows: [] }], closedDestination: null }))
  const fields = compileFields()
  const app = renderer.createApp({ render: () => Vue.h(fields, { modelValue: value.value, extensions: [], queues: [], queuesEnabled: false, disabled: !hydrated, 'onUpdate:modelValue': (next: typeof value.value) => { value.value = next } }) })
  const container = Vue.defineComponent({ setup(_, { slots }) { return () => Vue.h('div', null, slots.default?.()) } })
  for (const name of ['SharedSettingRow', 'SharedSubCard', 'UFormField', 'UBadge']) app.component(name, container)
  const input = Vue.defineComponent({ props: ['modelValue', 'disabled'], emits: ['update:modelValue'], setup(props, { attrs, emit }) { return () => Vue.h('input', { ...attrs, value: props.modelValue, disabled: props.disabled, onInput: (value: string) => emit('update:modelValue', value) }) } })
  for (const name of ['UInput', 'USelectMenu', 'SharedDateField']) app.component(name, input)
  app.component('UButton', Vue.defineComponent({ props: ['label', 'disabled'], setup(props, { attrs }) { return () => Vue.h('button', { ...attrs, disabled: props.disabled }, props.label) } }))
  app.component('UAlert', container)
  const errors: unknown[] = []
  app.config.errorHandler = error => { errors.push(error) }
  const root = node(); app.mount(root)
  return { root, app, value, errors }
}
const field = (root: HostNode, id: string) => byTestId(root, id)!

describe('telephony business-hours editing', () => {
  it('keeps a closed override when changing its date and turns it into custom opening windows', async () => {
    const screen = mountFields()
    expect(screen.errors).toEqual([])
    field(screen.root, 'telephony-hours-exception-date-0').props.onInput('2026-12-26')
    await Vue.nextTick()
    expect(businessHoursWrite(screen.value.value).exceptions).toEqual([{ date: '2026-12-26', windows: [] }])
    field(screen.root, 'telephony-hours-exception-add-window-0').props.onClick()
    await Vue.nextTick()
    field(screen.root, 'telephony-hours-exception-0-start-0').props.onInput('20:00')
    await Vue.nextTick()
    field(screen.root, 'telephony-hours-exception-0-end-0').props.onInput('24:00')
    await Vue.nextTick()
    expect(businessHoursWrite(screen.value.value).exceptions).toEqual([{ date: '2026-12-26', windows: [{ startMinute: 1200, endMinute: 1440 }] }])
    field(screen.root, 'telephony-hours-exception-0-remove-0').props.onClick()
    await Vue.nextTick()
    expect(businessHoursWrite(screen.value.value).exceptions[0]!.windows).toEqual([])
    screen.app.unmount()
  })

  it('adds independent weekly windows to the correct local weekday', async () => {
    const screen = mountFields()
    field(screen.root, 'telephony-hours-weekly-add-0').props.onClick()
    await Vue.nextTick()
    field(screen.root, 'telephony-hours-weekly-0-start-1').props.onInput('14:00')
    await Vue.nextTick()
    expect(businessHoursWrite(screen.value.value).weekly).toEqual([{ day: 0, startMinute: 540, endMinute: 720 }, { day: 0, startMinute: 840, endMinute: 1020 }])
    screen.app.unmount()
  })

  it('disables inputs and additions until hydration or for read-only access', () => {
    const screen = mountFields(false)
    expect(field(screen.root, 'telephony-hours-exception-date-0').props.disabled).toBe(true)
    expect(field(screen.root, 'telephony-hours-weekly-add-0').props.disabled).toBe(true)
    screen.app.unmount()
  })
})

const STORED_DESTINATION = { type: 'hangup', extension: null, queue: null, announcement: null }

async function mountCard(canEdit = true, initiallyHydrated = true, withdrawn = false, closedDestination: unknown = null) {
  const { useSettingsForm } = await import('../../../../../composables/settings/useSettingsForm')
  const draftModule = await import('../../../../../composables/telephony/businessHoursDraft')
  const destinationModule = await import('../../../../../composables/telephony/destinationDraft')
  const { ApiError } = await import('../../../../../composables/useApi')
  const saved = { timezone: 'Asia/Riyadh', weekly: [], exceptions: [{ date: '2026-12-25', windows: [] }], closedDestination }
  const $api = vi.fn(async (_path: string, options: { method?: string; body?: unknown }) => options.method === 'PUT' ? options.body : options.method === 'POST' ? { ...saved, closedDestination: null } : saved)
  const hydrated = Vue.ref(initiallyHydrated)
  const source = Vue.ref<unknown>()
  const error = Vue.ref<unknown>(null)
  const invalidated: unknown[] = []
  const loading = Vue.ref(true)
  const globals = { ref: Vue.ref, computed: Vue.computed, watch: Vue.watch, useApi: () => ({ $api }), useHydrated: () => hydrated, useMe: () => ({ me: Vue.ref({}) }), useI18n: () => ({ t: (key: string) => key }) }
  vi.stubGlobal('useI18n', globals.useI18n)
  const filename = new URL('../../../../../components/telephony/TelephonyBusinessHoursSettingsCard.vue', import.meta.url).pathname
  const code = ts.transpileModule(compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'business-hours-card', inlineTemplate: true }).content, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true } }).outputText
  const modules: Record<string, unknown> = {
    'vue': Vue, '@liwan/contracts': contracts,
    '@tanstack/vue-query': {
      useQuery: (options: { queryFn: (context: { signal: undefined }) => Promise<unknown> }) => {
        const refetch = async () => { try { source.value = await options.queryFn({ signal: undefined }) } catch (e) { error.value = e } finally { loading.value = false }; return { data: source.value, error: error.value, isError: !!error.value } }
        void refetch()
        return { data: source, error, isLoading: loading, refetch }
      },
      useQueryClient: () => ({ setQueryData: (_key: unknown, value: unknown) => { source.value = value }, invalidateQueries: async (filter: unknown) => { invalidated.push(filter) } }),
    },
    '@/composables/settings/useSettingsForm': { useSettingsForm },
    '@/composables/useApi': { ApiError },
    '@/composables/telephony/businessHoursDraft': draftModule,
    '@/composables/telephony/destinationDraft': destinationModule,
    '@/composables/telephony/linePresentation': { TELEPHONY_LINES_KEY: ['telephony', 'lines'] },
    '@/modules/registry': { hasFeature: () => true },
    '@/composables/telephony/queuePresentation': {
      TELEPHONY_QUEUES_FEATURE: 'telephony.queues',
      useTelephonyExtensionsQuery: () => ({ data: Vue.ref({ items: [] }) }),
      useTelephonyQueuesQuery: () => ({ data: Vue.ref({ items: [] }) }),
    },
    './TelephonyBusinessHoursFields.vue': compileFields(),
  }
  const exports: { default?: Vue.Component } = {}
  new Function('require', 'exports', ...Object.keys(globals), code)((name: string) => { if (!(name in modules)) throw new Error(`Unexpected ${name}`); return modules[name] }, exports, ...Object.values(globals))
  const app = renderer.createApp({ render: () => Vue.h(exports.default!, { id: 'businessHours', canEdit, withdrawn }) })
  const container = Vue.defineComponent({ setup(_, { slots }) { return () => Vue.h('div', null, slots.default?.()) } })
  for (const name of ['SharedSettingRow', 'SharedSubCard', 'UFormField', 'UBadge']) app.component(name, container)
  app.component('SharedSettingsCard', Vue.defineComponent({ props: ['message', 'dirty'], emits: ['save'], setup(props, { slots, emit }) { return () => Vue.h('div', { 'data-testid': 'card', 'data-message': props.message, 'data-dirty': props.dirty }, [slots.default?.(), Vue.h('button', { 'data-testid': 'save', onClick: () => emit('save') })]) } }))
  app.component('SharedPageState', Vue.defineComponent({ props: ['loading', 'error'], setup(props, { slots }) { return () => props.loading ? Vue.h('div') : Vue.h('div', null, slots.default?.()) } }))
  const input = Vue.defineComponent({ props: ['modelValue', 'disabled'], emits: ['update:modelValue'], setup(props, { attrs, emit }) { return () => Vue.h('input', { ...attrs, value: props.modelValue, disabled: props.disabled, onInput: (value: string) => emit('update:modelValue', value) }) } })
  for (const name of ['UInput', 'USelectMenu', 'SharedDateField']) app.component(name, input)
  app.component('UButton', Vue.defineComponent({ props: ['label', 'disabled'], setup(props, { attrs }) { return () => Vue.h('button', { ...attrs, disabled: props.disabled }, props.label) } }))
  app.component('UAlert', Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs }) { return () => Vue.h('div', attrs) } }))
  app.component('SharedInlineConfirm', Vue.defineComponent({ inheritAttrs: false, emits: ['confirm', 'cancel'], setup(_, { emit }) { return () => Vue.h('div', { 'data-testid': 'confirm', onConfirm: () => emit('confirm'), onCancel: () => emit('cancel') }) } }))
  const errors: unknown[] = []; app.config.errorHandler = e => { errors.push(e) }
  const root = node(); app.mount(root)
  for (let i = 0; i < 4; i++) { await new Promise(resolve => setTimeout(resolve)); await Vue.nextTick() }
  expect(errors).toEqual([])
  return { app, root, $api, hydrated, invalidated }
}

describe('business-hours settings API integration', () => {
  it('saves the edited closed date as zero windows in a typed PUT', async () => {
    const screen = await mountCard()
    field(screen.root, 'telephony-hours-exception-date-0').props.onInput('2026-12-26')
    await Vue.nextTick()
    field(screen.root, 'save').props.onClick()
    await new Promise(resolve => setTimeout(resolve)); await Vue.nextTick()
    const put = screen.$api.mock.calls.find(call => call[1].method === 'PUT')
    expect(put?.[0]).toBe('/api/v1/telephony/business-hours')
    expect(put?.[1].body).toEqual({ timezone: 'Asia/Riyadh', weekly: [], exceptions: [{ date: '2026-12-26', windows: [] }], closedDestination: null })
    expect(field(screen.root, 'telephony-hours-card').props['data-dirty']).toBe(false)
    screen.app.unmount()
  })

  it('refuses overlapping windows before sending and retains the editable draft', async () => {
    const screen = await mountCard()
    field(screen.root, 'telephony-hours-weekly-add-0').props.onClick(); await Vue.nextTick()
    field(screen.root, 'telephony-hours-weekly-add-0').props.onClick(); await Vue.nextTick()
    field(screen.root, 'save').props.onClick(); await new Promise(resolve => setTimeout(resolve)); await Vue.nextTick()
    expect(screen.$api.mock.calls.filter(call => call[1].method === 'PUT')).toEqual([])
    expect(field(screen.root, 'telephony-hours-card').props['data-message']).toBe('telephony.hours.invalid')
    expect(field(screen.root, 'telephony-hours-weekly-0-start-1').props.value).toBe('09:00')
    screen.app.unmount()
  })

  it('retains the draft on a server refusal and locks writes after access is revoked', async () => {
    const { ApiError } = await import('../../../../../composables/useApi')
    const screen = await mountCard()
    screen.$api.mockRejectedValueOnce(new ApiError(403, 'forbidden', 'Access revoked'))
    field(screen.root, 'telephony-hours-exception-date-0').props.onInput('2026-12-26'); await Vue.nextTick()
    field(screen.root, 'save').props.onClick(); await new Promise(resolve => setTimeout(resolve)); await Vue.nextTick()
    expect(field(screen.root, 'telephony-hours-card').props['data-message']).toBe('Access revoked')
    expect(field(screen.root, 'telephony-hours-exception-date-0').props.value).toBe('2026-12-26')
    expect(field(screen.root, 'telephony-hours-timezone').props.disabled).toBe(true)
    field(screen.root, 'save').props.onClick(); await Vue.nextTick()
    expect(screen.$api.mock.calls.filter(call => call[1].method === 'PUT')).toHaveLength(1)
    screen.app.unmount()
  })

  it('keeps users without management permission read-only', async () => {
    const screen = await mountCard(false)
    expect(field(screen.root, 'telephony-hours-timezone').props.disabled).toBe(true)
    expect(field(screen.root, 'telephony-hours-exception-date-0').props.disabled).toBe(true)
    for (const id of ['weekly-add-0', 'add-exception', 'exception-add-window-0', 'exception-remove-0']) expect(byTestId(screen.root, `telephony-hours-${id}`), id).toBeUndefined()
    field(screen.root, 'save').props.onClick(); await Vue.nextTick()
    expect(screen.$api.mock.calls.filter(call => call[1].method === 'PUT')).toEqual([])
    screen.app.unmount()
  })

  it('blocks writes while unhydrated and becomes editable after hydration', async () => {
    const screen = await mountCard(true, false)
    expect(field(screen.root, 'telephony-hours-timezone').props.disabled).toBe(true)
    field(screen.root, 'telephony-hours-weekly-add-0').props.onClick(); await Vue.nextTick()
    field(screen.root, 'save').props.onClick(); await Vue.nextTick()
    expect(screen.$api.mock.calls.filter(call => call[1].method === 'PUT')).toEqual([])
    screen.hydrated.value = true; await Vue.nextTick()
    expect(field(screen.root, 'telephony-hours-timezone').props.disabled).toBe(false)
    screen.app.unmount()
  })
})

describe('the business-hours controls of a manager', () => {
  it('offers every way to add and remove a window and an exception', async () => {
    const screen = await mountCard()
    for (const id of ['weekly-add-0', 'add-exception', 'exception-add-window-0', 'exception-remove-0']) expect(field(screen.root, `telephony-hours-${id}`).props.disabled, id).toBe(false)
    field(screen.root, 'telephony-hours-weekly-add-0').props.onClick(); await Vue.nextTick()
    expect(field(screen.root, 'telephony-hours-weekly-0-remove-0').props.disabled).toBe(false)
    field(screen.root, 'telephony-hours-exception-add-window-0').props.onClick(); await Vue.nextTick()
    expect(field(screen.root, 'telephony-hours-exception-0-remove-0').props.disabled).toBe(false)
    screen.app.unmount()
  })
})

describe('the business-hours card after the feature is withdrawn', () => {
  it('renders nothing while no closed destination is stored', async () => {
    const screen = await mountCard(true, true, true, null)
    expect(byTestId(screen.root, 'telephony-hours-card')).toBeUndefined()
    expect(byTestId(screen.root, 'telephony-hours-disable')).toBeUndefined()
    screen.app.unmount()
  })

  it('shows the stored schedule read-only and turns business hours off after the inline confirmation', async () => {
    const screen = await mountCard(true, true, true, STORED_DESTINATION)
    expect(byTestId(screen.root, 'telephony-hours-withdrawn')).toBeTruthy()
    expect(field(screen.root, 'telephony-hours-timezone').props.disabled).toBe(true)
    field(screen.root, 'save').props.onClick(); await Vue.nextTick()
    expect(screen.$api.mock.calls.filter(call => call[1].method === 'PUT')).toEqual([])
    expect(byTestId(screen.root, 'confirm')).toBeUndefined()
    field(screen.root, 'telephony-hours-disable').props.onClick(); await Vue.nextTick()
    expect(screen.$api.mock.calls.some(call => call[1].method === 'POST')).toBe(false)
    byTestId(screen.root, 'confirm')!.props.onConfirm()
    for (let i = 0; i < 4; i++) { await new Promise(resolve => setTimeout(resolve)); await Vue.nextTick() }
    const post = screen.$api.mock.calls.find(call => call[1].method === 'POST')
    expect(post?.[0]).toBe('/api/v1/telephony/business-hours/disable')
    expect(post?.[1].body).toEqual({})
    expect(screen.invalidated).toEqual([{ queryKey: ['telephony', 'lines'] }])
    expect(byTestId(screen.root, 'telephony-hours-card')).toBeUndefined()
    screen.app.unmount()
  })

  it('shows the refusal in the card and keeps the stored schedule when turning off fails', async () => {
    const { ApiError } = await import('../../../../../composables/useApi')
    const screen = await mountCard(true, true, true, STORED_DESTINATION)
    screen.$api.mockRejectedValueOnce(new ApiError(403, 'feature_not_included', 'Not included'))
    field(screen.root, 'telephony-hours-disable').props.onClick(); await Vue.nextTick()
    byTestId(screen.root, 'confirm')!.props.onConfirm()
    for (let i = 0; i < 4; i++) { await new Promise(resolve => setTimeout(resolve)); await Vue.nextTick() }
    expect(field(screen.root, 'telephony-hours-card').props['data-message']).toBe('Not included')
    expect(screen.invalidated).toEqual([])
    screen.app.unmount()
  })
})
