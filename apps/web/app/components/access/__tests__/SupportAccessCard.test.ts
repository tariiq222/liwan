import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { useSettingsForm } from '../../../composables/settings/useSettingsForm'
import { ApiError } from '../../../composables/useApi'

const access = (approval_settings: boolean) => ({ support_access_enabled: true, approval_settings, version: 'p1-v1' })

// The real card draws the footer; the stub shows what the form hands it and lets a test press «Save».
const card = Vue.defineComponent({
  inheritAttrs: false,
  props: ['id', 'dirty', 'canEdit', 'conflict'],
  emits: ['save'],
  setup(props, { emit, slots }) {
    return () => Vue.h('section', { 'data-card': props.id, 'data-dirty': props.dirty, 'data-can-edit': props.canEdit, 'data-conflict': props.conflict }, [
      Vue.h('button', { 'data-save': props.id, onClick: () => emit('save') }), slots.default?.(),
    ])
  },
})
const toggle = Vue.defineComponent({
  inheritAttrs: false,
  props: ['modelValue', 'disabled'], emits: ['update:modelValue'],
  setup: (props, { emit, attrs }) => () => Vue.h('button', { ...attrs, 'data-switch': props.modelValue, 'data-disabled': props.disabled, onClick: () => emit('update:modelValue', !props.modelValue) }),
})
const row = Vue.defineComponent({ setup: (_props, { slots }) => () => Vue.h('div', slots.default?.()) })
const stubs = { ...DEFAULT_STUBS, SharedSettingsCard: card, SharedSettingRow: row, USwitch: toggle }
const settle = async () => { await new Promise(resolve => setTimeout(resolve)); await Vue.nextTick() }
const common = { useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true) }
vi.stubGlobal('useI18n', common.useI18n)

function mount(canEdit: boolean, mutateAsync = vi.fn(async () => access(true))) {
  const value = access(false)
  const component = loadShared(resolve(import.meta.dirname, '../support/SupportAccessCard.vue'), {
    globals: common,
    modules: {
      '@/composables/settings/useSettingsForm': { useSettingsForm },
      '@/composables/useSupportAccess': { useUpdateSupportAccess: () => ({ mutateAsync }) },
      '@/utils/accessErrors': { accessSaveError: (error: unknown) => error },
    },
  })
  const app = hostRenderer.createApp({ render: () => Vue.h(component, { access: value, canEdit, reloadAccess: async () => value }) })
  for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
  const root = createHostNode(); app.mount(root)
  return {
    app, mutateAsync,
    card: () => findNode(root, n => n.props['data-card'] === 'support-access')!,
    toggle: (id = 'support-approval-settings') => findNode(root, n => n.props['data-testid'] === id)!,
    flip: (id = 'support-approval-settings') => (findNode(root, n => n.props['data-testid'] === id)!.props.onClick as () => void)(),
    save: () => (findNode(root, n => n.props['data-save'] === 'support-access')!.props.onClick as () => Promise<void>)(),
  }
}

describe('support access card', () => {
  it('an administrator saves the switch', async () => {
    const view = mount(true)
    expect(view.toggle().props['data-disabled']).toBe(false)
    view.flip(); await settle()
    expect(view.card().props['data-dirty']).toBe(true)
    await view.save(); await settle()
    expect(view.mutateAsync).toHaveBeenCalledWith({ support_access_enabled: true, approval_settings: true, expected_version: 'p1-v1' })
    view.app.unmount()
  })
  it('offers a distinct tenant-wide switch with its current state', () => {
    const view = mount(true)
    expect(view.toggle('support-access-enabled')?.props['data-switch']).toBe(true)
    view.app.unmount()
  })
  it('saves a general-access revocation without granting approval settings', async () => {
    const view = mount(true)
    view.flip('support-access-enabled'); await settle()
    await view.save(); await settle()
    expect(view.mutateAsync).toHaveBeenCalledWith({ support_access_enabled: false, approval_settings: false, expected_version: 'p1-v1' })
    view.app.unmount()
  })
  it('support sees it read-only', () => {
    const view = mount(false)
    expect(view.card().props['data-can-edit']).toBe(false)
    expect(view.toggle().props['data-disabled']).toBe(true)
    expect(view.toggle('support-access-enabled').props['data-disabled']).toBe(true)
    view.app.unmount()
  })
  it('a conflict locks the card', async () => {
    const view = mount(true, vi.fn(async () => { throw new ApiError(409, 'conflict', 'stale') }))
    view.flip(); await settle()
    await view.save(); await settle()
    expect(view.card().props['data-conflict']).toBe(true)
    expect(view.toggle().props['data-disabled']).toBe(true)
    expect(view.toggle('support-access-enabled').props['data-disabled']).toBe(true)
    view.app.unmount()
  })
})
