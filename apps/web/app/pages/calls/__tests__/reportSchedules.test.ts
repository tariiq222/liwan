import { resolve } from 'node:path'
import * as Vue from 'vue'
import * as contracts from '@liwan/contracts'
import { describe, expect, it, vi } from 'vitest'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../composables/useApi'

type Host = { type: string; text: string; props: Record<string, any>; children: Host[]; parent: Host | null }
const node = (type = 'root', text = ''): Host => ({ type, text, props: {}, children: [], parent: null })
const renderer = Vue.createRenderer<Host, Host>({
  patchProp: (el, key, _old, value) => { el.props[key] = value },
  insert(child, parent, anchor) {
    if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1)
    child.parent = parent
    const index = anchor ? parent.children.indexOf(anchor) : -1
    parent.children.splice(index < 0 ? parent.children.length : index, 0, child)
  },
  remove(child) { if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1) },
  createElement: type => node(type), createText: text => node('text', text), createComment: () => node('comment'),
  setText: (el, text) => { el.text = text }, setElementText: (el, text) => { el.text = text; el.children = [] },
  parentNode: el => el.parent, nextSibling: el => el.parent?.children[el.parent.children.indexOf(el) + 1] ?? null,
})
const all = (root: Host): Host[] => [root, ...root.children.flatMap(all)]
const find = (root: Host, id: string) => all(root).find(el => el.props['data-testid'] === id)!
const text = (root: Host): string => root.text + root.children.map(text).join('')
const schedule = { id: 5, name: 'Weekly service', frequency: 'weekly', time: '08:00', timezone: 'Asia/Riyadh', queue: null, recipients: [{ id: 7, name: 'Nora' }], active: false, nextRunAt: null, lastRunAt: null, lastStatus: 'never' }
const pass = (name: string) => Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) { return () => Vue.h(name, attrs, [slots.actions?.(), slots.default?.()]) } })

function mountForm(props: Record<string, unknown> = {}, hydrated = Vue.ref(true), failure?: ApiError, queues: Array<{ id: number; name: string; active: boolean }> = []) {
  const writes: unknown[] = []
  const $api = vi.fn(async (path: string, options: { method?: string; body?: unknown }) => {
    if (options.method) {
      writes.push({ path, ...options })
      if (failure) throw failure
      return { ...schedule, ...options.body as object }
    }
    if (path.endsWith('/recipients')) return { items: [{ id: 7, name: 'Nora' }], total: 1 }
    if (path.endsWith('/queues')) return { items: queues, total: queues.length }
    throw new Error(path)
  })
  const query = {
    useQuery: (options: any) => {
      const data = Vue.ref<unknown>(), error = Vue.ref<unknown>(null), isLoading = Vue.ref(true)
      const run = async () => { try { data.value = await options.queryFn({ signal: undefined }) } catch (e) { error.value = e } finally { isLoading.value = false } }
      void run()
      return { data, error, isLoading, refetch: run }
    },
    useQueryClient: () => ({ invalidateQueries: vi.fn() }),
  }
  const component = loadShared(resolve(import.meta.dirname, '../../../components/telephony/TelephonyReportScheduleForm.vue'), {
    globals: { reactive: Vue.reactive, useHydrated: () => hydrated, useApi: () => ({ $api }), useMe: () => ({ me: Vue.ref({ tz: 'Asia/Riyadh' }) }) },
    modules: { '@liwan/contracts': contracts, '@tanstack/vue-query': query, '@/composables/useApi': { ApiError } },
  })
  const app = renderer.createApp({ render: () => Vue.h(component, { backTo: '/calls/reports', ...props }) })
  for (const name of ['SharedFormSection', 'SharedFormActions', 'SharedSettingRow', 'SharedUnsavedChanges']) app.component(name, pass(name))
  app.component('UFormField', Vue.defineComponent({ props: ['label', 'help', 'error'], setup(props, { slots }) { return () => Vue.h('div', [Vue.h('label', props.label), Vue.h('p', props.help), slots.default?.(), props.error ? Vue.h('p', { role: 'alert' }, props.error) : null]) } }))
  app.component('UAlert', Vue.defineComponent({ props: ['description'], setup(props) { return () => Vue.h('p', { role: 'alert' }, props.description) } }))
  for (const name of ['UInput', 'USelect', 'USelectMenu', 'USwitch']) app.component(name, Vue.defineComponent({
    inheritAttrs: false, props: ['modelValue', 'disabled', 'items'], emits: ['update:modelValue', 'update:searchTerm'],
    setup(props, { attrs, emit }) { return () => Vue.h('input', { ...attrs, value: props.modelValue, disabled: props.disabled, items: props.items, onPick: (value: unknown) => emit('update:modelValue', value), onSearch: (value: string) => emit('update:searchTerm', value) }) },
  }))
  app.component('UButton', Vue.defineComponent({ inheritAttrs: false, props: ['label', 'disabled'], setup(props, { attrs }) { return () => Vue.h('button', { ...attrs, disabled: props.disabled }, props.label) } }))
  const root = node()
  app.mount(root)
  return { root, app, writes, $api }
}
const settle = async () => { await Promise.resolve(); await Vue.nextTick(); await Promise.resolve(); await Vue.nextTick() }
const submit = async (root: Host) => { find(root, 'report-schedule-form').props.onSubmit({ preventDefault() {} }); await settle() }

describe('scheduled report form', () => {
  it('requires a name and authorized recipients before saving', async () => {
    const screen = mountForm()
    await settle()
    await submit(screen.root)
    expect(screen.writes).toEqual([])
    expect(text(screen.root)).toContain('telephony.schedules.nameRequired')
    expect(text(screen.root)).toContain('telephony.schedules.recipientsRequired')
    expect(find(screen.root, 'report-schedule-active').props.value).toBe(false)
    screen.app.unmount()
  })
  it('creates an inactive schedule with recipient ids and no addresses, clearing dirty state after success', async () => {
    const screen = mountForm()
    await settle()
    find(screen.root, 'report-schedule-name').props.onPick(' Daily service ')
    find(screen.root, 'report-schedule-recipients').props.onPick([7])
    await Vue.nextTick()
    expect(all(screen.root).find(el => el.type === 'SharedUnsavedChanges')?.props.dirty).toBe(true)
    await submit(screen.root)
    expect(screen.writes).toEqual([{ path: '/api/v1/telephony/report-schedules', method: 'POST', body: { name: 'Daily service', frequency: 'daily', time: '08:00', timezone: 'Asia/Riyadh', queueId: null, recipientIds: [7], active: false }, schema: contracts.TelephonyReportScheduleSchema }])
    expect(all(screen.root).find(el => el.type === 'SharedUnsavedChanges')?.props.dirty).toBe(false)
    screen.app.unmount()
  })
  it('keeps controls and saving locked until hydration, then edits using full PATCH and shows server permission refusal', async () => {
    const hydrated = Vue.ref(false)
    const screen = mountForm({ schedule }, hydrated, new ApiError(403, 'forbidden', 'Permission withdrawn'))
    await settle()
    expect(find(screen.root, 'report-schedule-submit').props.disabled).toBe(true)
    await submit(screen.root)
    expect(screen.writes).toEqual([])
    hydrated.value = true
    await Vue.nextTick()
    expect(find(screen.root, 'report-schedule-submit').props.disabled).toBe(false)
    find(screen.root, 'report-schedule-active').props.onPick(true)
    await submit(screen.root)
    expect(screen.writes).toHaveLength(1)
    expect(screen.writes[0]).toMatchObject({ path: '/api/v1/telephony/report-schedules/5', method: 'PATCH', body: { name: 'Weekly service', frequency: 'weekly', active: true, recipientIds: [7] } })
    expect(text(screen.root)).toContain('Permission withdrawn')
    screen.app.unmount()
  })
  it('rejects malformed time, unknown timezones, duplicates and more than twenty recipients before sending', async () => {
    const screen = mountForm({ schedule })
    await settle()
    find(screen.root, 'report-schedule-time').props.onPick('25:99')
    find(screen.root, 'report-schedule-timezone').props.onPick('Wrong/Zone')
    find(screen.root, 'report-schedule-recipients').props.onPick([7, 7])
    await submit(screen.root)
    expect(screen.writes).toEqual([])
    expect(text(screen.root)).toContain('telephony.schedules.timeInvalid')
    expect(text(screen.root)).toContain('telephony.schedules.timezoneInvalid')
    expect(text(screen.root)).toContain('telephony.schedules.recipientsRequired')
    find(screen.root, 'report-schedule-recipients').props.onPick(Array.from({ length: 21 }, (_, i) => i + 1))
    await submit(screen.root)
    expect(screen.writes).toEqual([])
    screen.app.unmount()
  })
  it('offers only active queues', async () => {
    const screen = mountForm({}, undefined, undefined, [{ id: 2, name: 'Active', active: true }, { id: 3, name: 'Inactive', active: false }])
    await settle()
    expect(find(screen.root, 'report-schedule-queue').props.items.map((item: { value: string }) => item.value)).toEqual(['all', '2'])
    screen.app.unmount()
  })
  it('keeps the name of an archived queue and requires another queue before saving', async () => {
    const screen = mountForm({ schedule: { ...schedule, queue: { id: 3, name: 'Retired' } } }, undefined, undefined, [{ id: 3, name: 'Retired', active: false }])
    await settle()
    expect(find(screen.root, 'report-schedule-queue').props.items).toContainEqual({ value: '3', label: 'Retired', disabled: true })
    await submit(screen.root)
    expect(screen.writes).toEqual([])
    expect(text(screen.root)).toContain('telephony.schedules.queueInactive')
    find(screen.root, 'report-schedule-queue').props.onPick('all')
    await submit(screen.root)
    expect(screen.writes[0]).toMatchObject({ body: { queueId: null } })
    screen.app.unmount()
  })
  it('still stops an active schedule whose queue was archived', async () => {
    const screen = mountForm({ schedule: { ...schedule, active: true, queue: { id: 3, name: 'Retired' } } }, undefined, undefined, [{ id: 3, name: 'Retired', active: false }])
    await settle()
    find(screen.root, 'report-schedule-active').props.onPick(false)
    await submit(screen.root)
    expect(screen.writes[0]).toMatchObject({ method: 'PATCH', body: { queueId: 3, active: false } })
    screen.app.unmount()
  })
})

describe('schedule route authorization', () => {
  it('requires supervision and queues on direct create and edit URLs', async () => {
    const { canReachPath } = await import('../../../utils/accessPolicy')
    const identity = (capabilities: string[], features = ['telephony.enabled', 'telephony.queues']) => ({ capabilities, platform: { readable_features: features, writable_features: features } })
    for (const path of ['/calls/report-schedules/new', '/calls/report-schedules/5/edit']) {
      expect(canReachPath(identity(['telephony.use']), path)).toBe(false)
      expect(canReachPath(identity(['telephony.use', 'telephony.supervise']), path)).toBe(true)
      expect(canReachPath(identity(['telephony.use', 'telephony.supervise'], ['telephony.enabled']), path)).toBe(false)
    }
  })
  it('removes access as soon as use, supervision, or the queues feature is withdrawn', async () => {
    const { useReportScheduleAccess } = await import('../../../composables/telephony/useReportSchedules')
    const me = Vue.ref<{ role?: string; capabilities: string[]; platform: { readable_features: string[]; writable_features: string[] } }>({ capabilities: ['telephony.use', 'telephony.supervise'], platform: { readable_features: ['telephony.enabled', 'telephony.queues'], writable_features: ['telephony.enabled', 'telephony.queues'] } })
    vi.stubGlobal('computed', Vue.computed)
    vi.stubGlobal('useMe', () => ({ me }))
    const access = useReportScheduleAccess()
    expect(access.value).toBe(true)
    me.value.role = 'vendor'
    expect(access.value, 'vendor support keeps no schedule').toBe(false)
    me.value.role = 'employee'
    me.value.capabilities = ['telephony.supervise']
    expect(access.value).toBe(false)
    me.value.capabilities = ['telephony.use']
    expect(access.value).toBe(false)
    me.value.capabilities = ['telephony.use', 'telephony.supervise']
    me.value.platform.readable_features = ['telephony.enabled']
    expect(access.value).toBe(false)
    vi.unstubAllGlobals()
  })
})
