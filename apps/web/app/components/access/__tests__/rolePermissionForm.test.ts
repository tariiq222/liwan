import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { mutation, setupSfc } from './sfcSetup'

const file = resolve(import.meta.dirname, '../roles/RolePermissionForm.vue')
const permission = (key: string) => ({ key, domain: key.split('.')[0], label: { ar: key, en: key }, description: { ar: '', en: '' }, dependencies: [], custom_role_allowed: true, sensitive: false })
const catalog = [permission('inbox.conversations.read')]
// The plan opened the inbox and closed HR after this role was made.
const role = {
  id: 3, key: 'custom_3', name: { ar: 'دور', en: 'Role' }, description: '', type: 'custom', protected: false, active: true, assignable: true, user_count: 0, version: 'r1',
  permissions: ['hr.employees.read', 'inbox.conversations.read'], allowed_actions: ['read', 'edit'],
}

function bindings(update: (input: unknown) => Promise<unknown>) {
  const draft = Vue.ref<{ permissions: string[] }>({ permissions: [] })
  return {
    draft,
    useSettingsForm: ({ source, read, save }: { source: () => typeof role; read: (value: typeof role) => { permissions: string[] }; save: (values: unknown, latest: typeof role) => Promise<unknown> }) => {
      draft.value = read(source())
      return { draft, state: Vue.ref({ dirty: true, saving: false, reloading: false, message: '' }), save: () => save(draft.value, source()), revert: vi.fn(), reload: vi.fn() }
    },
    useUpdateAdminRole: () => mutation(update),
  }
}

function form(over: Record<string, unknown> = {}) {
  const update = vi.fn(async (_input: { patch: { permissions: string[] } }) => ({}))
  const { draft, ...mocks } = bindings(update as (input: unknown) => Promise<unknown>)
  const { state } = setupSfc(file, { role, permissions: catalog, ...over }, {
    ...mocks, joinList: (items: string[]) => items.join(', '), accessSaveError: (error: unknown) => error, permissionDomainLabel: (domain: string) => domain, builtinRoleDescription: () => '',
    useI18n: () => ({ t: (key: string, params?: { key?: string }) => (params?.key ? `${key}(${params.key})` : key), te: () => false, locale: Vue.ref('en') }),
  })
  return { state, draft, update }
}

const html = (props: Record<string, unknown>) => {
  const { draft: _draft, ...mocks } = bindings(async () => ({}))
  return renderShared(file, { role, permissions: catalog, ...props }, {}, {
    messages: { 'access.roles.closedPermission': 'closed application: {key}' },
    stubs: {
      ...DEFAULT_STUBS,
      ...Object.fromEntries(['SharedSettingsCard', 'SharedSubCard', 'UFormField', 'UInput', 'UTextarea', 'SharedStatusBadge'].map(tag => [tag, Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })])),
      UCheckbox: Vue.defineComponent({ props: ['label', 'modelValue', 'disabled'], setup: (props, { slots }) => () => Vue.h('p', { 'data-checked': String(props.modelValue), 'data-disabled': String(props.disabled) }, [props.label, slots.label?.()]) }),
    },
    modules: {
      '@/utils/listFormat': { joinList: (items: string[]) => items.join(', ') },
      '@/composables/settings/useSettingsForm': { useSettingsForm: mocks.useSettingsForm },
      '@/composables/useAdminRoles': { useUpdateAdminRole: mocks.useUpdateAdminRole },
      '@/utils/accessErrors': { accessSaveError: (error: unknown) => error },
      '@/utils/labelFallback': { permissionDomainLabel: (domain: string) => `domain:${domain}`, builtinRoleDescription: () => '' },
    },
  })
}

describe('the permissions of closed applications a role still holds', () => {
  it('are rows of their own that an editor can clear', async () => {
    expect(await html({})).toMatch(/domain:hr<\/h3>.*data-checked="true" data-disabled="false">closed application: hr\.employees\.read</s)
    const { state, draft, update } = form()
    state.toggleClosedPermission('hr.employees.read', false)
    expect(draft.value.permissions).toEqual(['inbox.conversations.read'])
    // The row stays until the save, so a slip can be undone.
    expect(state.closedGroups.value).toEqual([['hr', ['hr.employees.read']]])
    expect(state.changeGroups.value.map((group: { key: string }) => group.key)).toEqual(['removed', 'retained'])
    expect(state.permissionLabel('hr.employees.read')).toBe('access.roles.closedPermission(hr.employees.read)')
    await state.saveRole()
    expect(update.mock.calls[0]![0].patch.permissions).toEqual(['inbox.conversations.read'])
    state.toggleClosedPermission('hr.employees.read', true)
    expect(draft.value.permissions).toEqual(['hr.employees.read', 'inbox.conversations.read'])
  })

  it('show on the read-only page without a way to change them', async () => {
    expect(await html({ readonly: true })).toMatch(/data-checked="true" data-disabled="true">closed application: hr\.employees\.read</)
  })

  it('are not guessed before the catalog has loaded', () => {
    expect(form({ permissions: [] }).state.closedGroups.value).toEqual([])
  })
})
