import { resolve } from 'node:path'
import { QueryClient } from '@tanstack/query-core'
import * as Vue from 'vue'
import { renderToString } from '@vue/server-renderer'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, fakeT, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { invalidateProjectSettingsCaches, projectSettingsKeys } from '../../../composables/useProjectSettings'
import { ApiError } from '../../../composables/useApi'
import { useSettingsForm } from '../../../composables/settings/useSettingsForm'
import { hasFeature } from '../../../modules/registry'
import { saveErrorMessage } from '../../../utils/formFeedback'

const filename = resolve(import.meta.dirname, '../ProjectSettingsForm.vue')

type Node = { type: string; props: Record<string, any>; style: Record<string, string>; children: Node[]; parent: Node | null; text?: string }
const node = (type = 'root'): Node => ({ type, props: {}, style: {}, children: [], parent: null })
const renderer = Vue.createRenderer<Node, Node>({
  patchProp: (el, key, _old, value) => { el.props[key] = value },
  insert(el, parent) { el.parent = parent; parent.children.push(el) },
  remove(el) { if (el.parent) el.parent.children.splice(el.parent.children.indexOf(el), 1) },
  createElement: node, createText: text => ({ ...node('text'), text }), createComment: text => ({ ...node('comment'), text }),
  setText: (el, text) => { el.text = text }, setElementText: (el, text) => { el.text = text; el.children = [] },
  parentNode: el => el.parent, nextSibling: el => el.parent?.children[el.parent.children.indexOf(el) + 1] ?? null,
})

const passthrough = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) { return () => Vue.h('div', attrs, slots.default?.()) } })
// The real card draws a form and footer; the stub shows what the form hands it and lets a test press «Save changes».
const card = Vue.defineComponent({
  inheritAttrs: false,
  props: ['id', 'dirty', 'canEdit', 'title', 'description'],
  emits: ['save'],
  setup(props, { emit, slots }) {
    return () => Vue.h('section', { 'data-card': props.id, 'data-dirty': props.dirty, 'data-can-edit': props.canEdit }, [
      Vue.h('p', props.description), Vue.h('button', { 'data-save': props.id, onClick: () => emit('save') }), slots.default?.(),
    ])
  },
})
const guard = Vue.defineComponent({ props: ['dirty'], setup: props => () => Vue.h('i', { 'data-guard': props.dirty }) })
const recordSection = Vue.defineComponent({
  inheritAttrs: false,
  setup(_, { attrs, slots }) {
    return () => Vue.h('div', attrs, [slots.actions ? Vue.h('div', { 'data-slot': 'actions' }, slots.actions()) : null, slots.default?.()])
  },
})
const stubs = {
  ...DEFAULT_STUBS,
  SharedUnsavedChanges: guard,
  ...Object.fromEntries(['UFormField', 'USelect', 'URadioGroup', 'SharedSettingRow', 'SharedSegmentedControl', 'SharedOptionCards', 'USwitch', 'UInputNumber', 'StageListEditor', 'ChangeCategoriesPanel'].map(name => [name, passthrough])),
  SharedRecordSection: recordSection,
  SharedSettingsCard: card,
}

const settings = (extensions: unknown[] = []) => ({
  planning_tool_policy:'optional',governance_tool_policy:'optional',finance_tool_policy:'optional',
  project_creators: 'managers', default_stages: [{ name: 'A', fold: false }], require_manager_on_create: true,
  require_end_date_on_create: true, default_completion_approval: 'none', deadline_reminders_enabled: true,
  deadline_reminders_days_before: 1, overdue_digest_enabled: true, require_charter_approval: false, close_with_open_tasks: 'block', register_status_transitions: 'sequence', change_control_mode: 'optional', baseline_gate: 'warning', evm_progress_method: 'binary', extensions,
})

const categoriesPanel = Vue.defineComponent({ props: { canEdit: Boolean }, setup: props => () => Vue.h('div', { 'data-categories-can-edit': String(props.canEdit) }) })
const toastAdd = vi.fn()
function load(updateSettings: (patch: object) => Promise<unknown> = vi.fn(async (patch: object) => ({ ...settings(), ...patch })), identity?: object) {
  const hydrated = Vue.ref(true)
  return {
    updateSettings,
    component: loadShared(filename, {
      messages: {},
      modules: {
        '@/modules/registry': { hasFeature },
        '@/components/pmo/projects/StageListEditor.vue': { __esModule: true, default: passthrough },
        '@/components/pmo/projects/settings/ChangeCategoriesPanel.vue': { __esModule: true, default: categoriesPanel },
        '@/composables/settings/useSettingsForm': { useSettingsForm },
        '@/composables/settings/useApprovalSettingsLock': { useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }) },
        '@/composables/useApi': { ApiError },
        '@/utils/formFeedback': { saveErrorMessage },
        '@/composables/useProjectSettings': {
          useProjectSettings: () => ({ refetch: async () => ({ data: settings() }) }),
          useUpdateProjectSettings: () => ({ mutateAsync: updateSettings, isPending: Vue.ref(false) }),
        },
      },
      globals: { useMe: () => ({ me: Vue.ref(identity) }), useHydrated: () => hydrated, useToast: () => ({ add: toastAdd }) },
    }),
  }
}

async function render(props: { settings: ReturnType<typeof settings>; canEdit: boolean }) {
  const app = Vue.createSSRApp({ render: () => Vue.h(load().component, props) })
  app.config.globalProperties.$t = fakeT() as never
  for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
  return renderToString(app)
}

beforeEach(() => { toastAdd.mockClear(); vi.stubGlobal('useI18n', () => ({ t: (key: string) => key })) })

describe('ProjectSettingsForm production template', () => {
  const retained = ['pmo.enabled', 'pmo.change_control', 'pmo.baselines', 'pmo.evm']
  it.each([
    ['not included', { entitlements: { 'pmo.enabled': true } }, ['project-change-control', 'project-baseline-gate', 'project-evm-progress']],
    ['only retained for reading', { platform: { readable_features: retained, writable_features: ['pmo.enabled'] } }, ['project-change-control', 'project-baseline-gate']],
  ])('omits the controls of a sub-feature that is %s', async (_, identity, hidden) => {
    const app = Vue.createSSRApp({ render: () => Vue.h(load(undefined, identity).component, { settings: settings(), canEdit: true }) })
    app.config.globalProperties.$t = fakeT() as never
    for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
    const html = await renderToString(app)
    for (const id of hidden) expect(html).not.toContain(`id="${id}"`)
  })
  it.each([
    ['writable', retained, 'data-categories-can-edit="true"'],
    ['only retained for reading', ['pmo.enabled'], 'data-categories-can-edit="false"'],
  ])('shows the change categories while change control is %s', async (_, writable, expected) => {
    const app = Vue.createSSRApp({ render: () => Vue.h(load(undefined, { platform: { readable_features: retained, writable_features: writable } }).component, { settings: settings(), canEdit: true }) })
    app.config.globalProperties.$t = fakeT() as never
    for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
    expect(await renderToString(app)).toContain(expected)
  })
  it('replaces the saved settings and makes create defaults ask the server again', async () => {
    const queryClient = new QueryClient()
    await queryClient.prefetchQuery({ queryKey: projectSettingsKeys.all, queryFn: async () => ({ project_creators: 'managers' }) })
    await queryClient.prefetchQuery({ queryKey: projectSettingsKeys.createDefaults, queryFn: async () => ({ require_manager_on_create: false }) })

    invalidateProjectSettingsCaches(queryClient, { project_creators: 'employees' } as never)

    // The server answered with the settings, so they are authoritative.
    expect(queryClient.getQueryData(projectSettingsKeys.all)).toEqual({ project_creators: 'employees' })
    // The defaults are derived from them by the server, so a local guess would
    // be wrong: /projects/new has to ask again.
    expect(queryClient.getQueryState(projectSettingsKeys.createDefaults)?.isInvalidated).toBe(true)
    expect(queryClient.getQueryData(projectSettingsKeys.createDefaults), 'the stale answer stays visible until the refetch lands')
      .toEqual({ require_manager_on_create: false })
    queryClient.clear()
  })

  it('renders one settings card per group, each under its anchor id', async () => {
    const html = await render({ settings: settings(), canEdit: true })
    for (const id of ['project-creation', 'project-tools', 'project-approval', 'project-finance', 'project-reminders']) expect(html).toContain(`data-card="${id}"`)
    expect(html).toContain('settings.projects.createRequirements.manager')
    expect(html).toContain('settings.projects.tools.hint')
    expect(html).toContain('settings.projects.governance.hint')
    expect(html).toContain('settings.projects.finance.hint')
    expect(html).toContain('settings.projects.reminders.digest')
    expect(html).toContain('data-testid="project-defaults-autosaved"')
    expect(html).toContain('settings.projects.switchState.on')
    expect(html).toContain('settings.projects.switchState.off')
    expect(html).not.toContain('settings.projects.defaultStages.label')
    expect(html).not.toContain('data-card="project-extensions"')
  })

  it('hides cards outside the active tab while keeping them mounted when inTab is provided', async () => {
    const app = Vue.createSSRApp({ render: () => Vue.h(load().component, { settings: settings(), canEdit: true, inTab: (id: string) => id === 'project-tools' || id === 'project-approval' }) })
    app.config.globalProperties.$t = fakeT() as never
    for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
    const html = await renderToString(app)
    expect(html).toMatch(/data-card="project-creation"[^>]*style="display:none;?"/)
    expect(html).toMatch(/data-card="project-tools"(?![^>]*display:none)/)
    expect(html).toMatch(/data-card="project-approval"(?![^>]*display:none)/)
    expect(html).toMatch(/data-card="project-finance"[^>]*style="display:none;?"/)
    expect(html).toMatch(/data-card="project-reminders"[^>]*style="display:none;?"/)
  })

  it('hands a view-only manager the same cards without edit rights', async () => {
    const html = await render({ settings: settings(), canEdit: false })
    expect(html).toContain('data-can-edit="false"')
    expect(html).not.toContain('data-can-edit="true"')
  })

  it('renders the settings other applications add, each with the server label and help', async () => {
    const html = await render({
      settings: settings([
        { name: 'mode', kind: 'selection', label: 'Cost center mode', help: 'Auto creates one per project', value: 'auto', options: [{ value: 'auto', label: 'Automatic' }] },
        { name: 'flag', kind: 'boolean', label: 'A switch', help: null, value: true },
      ]),
      canEdit: true,
    })
    expect(html).toContain('data-card="project-extensions"')
    expect(html).toContain('Cost center mode')
    expect(html).toContain('Auto creates one per project')
    expect(html).toContain('settings-extension-mode')
    expect(html).toContain('A switch')
    expect(html).toContain('settings-extension-flag')
  })

  function mount(
    updateSettings?: ReturnType<typeof vi.fn<NonNullable<Parameters<typeof load>[0]>>>,
    overrides: Partial<ReturnType<typeof settings>> = {},
  ) {
    const current = Vue.ref({ ...settings(), ...overrides })
    const updater = updateSettings ?? vi.fn(async (patch: object) => {
      current.value = { ...current.value, ...patch }
      return current.value
    })
    const { component } = load(updater)
    const app = renderer.createApp({ render: () => Vue.h(component, { settings: current.value, canEdit: true }) })
    for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
    const root = node(); app.mount(root)
    const find = (match: (el: Node) => boolean, el: Node = root): Node | undefined => match(el) ? el : el.children.map(child => find(match, child)).find(Boolean)
    return { app, updateSettings: updater, find, byId: (id: string) => find(el => el.props.id === id)!, save: (card: string) => find(el => el.props['data-save'] === card)!.props.onClick() }
  }
  const settle = async () => { await new Promise(resolve => setTimeout(resolve)); await Vue.nextTick() }

  it('saves only the fields its card changed and confirms with a toast', async () => {
    const h = mount()
    h.byId('settings-require-manager').props['onUpdate:modelValue'](false)
    await Vue.nextTick()
    expect(h.find(el => el.props['data-card'] === 'project-creation')!.props['data-dirty']).toBe(true)
    expect(h.find(el => el.props['data-card'] === 'project-reminders')!.props['data-dirty']).toBe(false)
    h.save('project-creation'); await settle()
    expect(h.updateSettings).toHaveBeenCalledWith({ require_manager_on_create: false })
    expect(toastAdd).toHaveBeenCalledWith(expect.objectContaining({ title: 'settings.projects.saved', color: 'success' }))
    h.app.unmount()
  })

  it('refuses an emptied or out-of-range reminder day count without sending it', async () => {
    const h = mount()
    for (const value of [undefined, 31, 1.5]) {
      h.byId('reminder-days').props['onUpdate:modelValue'](value); await Vue.nextTick()
      h.save('project-reminders'); await settle()
      expect(h.updateSettings).not.toHaveBeenCalled()
      expect(h.find(el => el.props.error === 'settings.projects.reminders.daysInvalid')).toBeDefined()
    }
    h.byId('reminder-days').props['onUpdate:modelValue'](5); await Vue.nextTick()
    expect(h.find(el => el.props.error === 'settings.projects.reminders.daysInvalid')).toBeUndefined()
    h.save('project-reminders'); await settle()
    expect(h.updateSettings).toHaveBeenCalledWith({ deadline_reminders_days_before: 5 })
    h.app.unmount()
  })

  it('rejects required governance gates until the policy is enabled across the tools and governance cards', async () => {
    const h = mount()
    h.byId('settings-require-charter-approval').props['onUpdate:modelValue'](true)
    await Vue.nextTick(); h.save('project-approval'); await settle()
    expect(h.updateSettings).not.toHaveBeenCalled()
    h.find(el => el.props['data-testid'] === 'settings-project-tool-governance')!.props['onUpdate:modelValue']('enabled')
    await Vue.nextTick(); h.save('project-approval'); await settle()
    expect(h.updateSettings.mock.calls).toEqual([
      [{ governance_tool_policy: 'enabled' }],
      [{ require_charter_approval: true }],
    ])
    h.app.unmount()
  })

  it('saves governance gate relaxation before disabling the governance tool when both change together', async () => {
    const h = mount(undefined, { governance_tool_policy: 'enabled', require_charter_approval: true })
    h.find(el => el.props['data-testid'] === 'settings-project-tool-governance')!.props['onUpdate:modelValue']('disabled')
    await Vue.nextTick(); h.save('project-tools'); await settle()
    expect(h.updateSettings).not.toHaveBeenCalled()
    h.byId('settings-require-charter-approval').props['onUpdate:modelValue'](false)
    await Vue.nextTick(); h.save('project-tools'); await settle()
    expect(h.updateSettings.mock.calls).toEqual([
      [{ require_charter_approval: false }],
      [{ governance_tool_policy: 'disabled' }],
    ])
    h.app.unmount()
  })

  it('stores the same raw values across the split governance and finance cards', async () => {
    const h = mount()
    h.find(el => el.props['data-testid'] === 'settings-evm-progress')!.props['onUpdate:modelValue']('manual')
    h.find(el => el.props['data-testid'] === 'settings-close-with-open-tasks')!.props['onUpdate:modelValue']('allow_with_warning')
    h.find(el => el.props['data-testid'] === 'settings-register-transitions')!.props['onUpdate:modelValue']('free')
    await Vue.nextTick()
    h.save('project-approval'); await settle()
    h.save('project-finance'); await settle()
    expect(h.updateSettings.mock.calls).toEqual([
      [{ close_with_open_tasks: 'allow_with_warning', register_status_transitions: 'free' }],
      [{ evm_progress_method: 'manual' }],
    ])
    h.app.unmount()
  })

  it('keeps the leave guard on while a failed stage save waits for a retry', async () => {
    const h = mount(vi.fn(async () => { throw new ApiError(500, 'internal', 'down') }))
    const guardState = () => h.find(el => 'data-guard' in el.props)!.props['data-guard']
    expect(guardState()).toBe(false)
    h.find(el => typeof el.props.onAdd === 'function')!.props.onAdd('New stage'); await settle()
    expect(h.find(el => el.props['data-testid'] === 'stage-save-feedback')).toBeDefined()
    expect(guardState()).toBe(true)
    h.app.unmount()
  })
})
