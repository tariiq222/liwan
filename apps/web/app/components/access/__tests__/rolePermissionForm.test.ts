import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { mutation, setupSfc } from './sfcSetup'

const file = resolve(import.meta.dirname, '../roles/RolePermissionForm.vue')
const permission = (key: string, ar: string, en: string, dependencies: string[] = []) => ({ key, domain: key.split('.')[0], label: { ar, en }, description: { ar: '', en: '' }, dependencies, custom_role_allowed: true, sensitive: false })
const catalog = [permission('hr.employees.read', 'قراءة الموظفين', 'Read employees')]
// The plan closed the payroll module and the CRM application after this role was made.
const closed = [
  permission('hr.payroll.read', 'قراءة الرواتب', 'Read payroll', ['hr.employees.read']),
  permission('crm.leads.read', 'قراءة الفرص', 'Read opportunities'),
]
const role = {
  id: 3, key: 'custom_3', name: { ar: 'دور', en: 'Role' }, description: '', type: 'custom', protected: false, active: true, assignable: true, user_count: 0, version: 'r1',
  permissions: ['crm.leads.read', 'hr.employees.read', 'hr.payroll.read'], closed_permissions: closed, allowed_actions: ['read', 'edit'],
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
  it('are named rows of their own that an editor can clear', async () => {
    expect(await html({})).toMatch(/domain:crm<\/h3>.*data-checked="true" data-disabled="false">.*closed application: قراءة الفرص</s)
    const { state, draft, update } = form()
    state.togglePermission(closed[1], false)
    expect(draft.value.permissions).toEqual(['hr.employees.read', 'hr.payroll.read'])
    // The row stays until the save, so a slip can be undone.
    expect(state.groupedPermissions.value.map(([domain, items]: [string, { key: string }[]]) => [domain, items.map(item => item.key)])).toEqual([
      ['hr', ['hr.employees.read', 'hr.payroll.read']], ['crm', ['crm.leads.read']],
    ])
    expect(state.changeGroups.value.map((group: { key: string }) => group.key)).toEqual(['removed', 'retained'])
    expect(state.permissionLabel('crm.leads.read')).toBe('access.roles.closedPermission(Read opportunities)')
    await state.saveRole()
    expect(update.mock.calls[0]![0].patch.permissions).toEqual(['hr.employees.read', 'hr.payroll.read'])
    state.togglePermission(closed[1], true)
    expect(draft.value.permissions).toEqual(['crm.leads.read', 'hr.employees.read', 'hr.payroll.read'])
  })

  it('go with the listed permission they require, which comes back with them', async () => {
    const { state, draft, update } = form()
    state.togglePermission(catalog[0], false)
    expect(draft.value.permissions).toEqual(['crm.leads.read'])
    await state.saveRole()
    // The server refuses hr.payroll.read without hr.employees.read (missing_dependency).
    expect(update.mock.calls[0]![0].patch.permissions).toEqual(['crm.leads.read'])
    state.togglePermission(closed[0], true)
    expect(draft.value.permissions).toEqual(['crm.leads.read', 'hr.employees.read', 'hr.payroll.read'])
  })

  it('show on the read-only page without a way to change them', async () => {
    expect(await html({ readonly: true })).toMatch(/data-checked="true" data-disabled="true">.*closed application: قراءة الرواتب</)
  })

  it('wait for the catalog, whose permissions may require them', () => {
    expect(form({ permissions: [] }).state.groupedPermissions.value).toEqual([])
  })
})
