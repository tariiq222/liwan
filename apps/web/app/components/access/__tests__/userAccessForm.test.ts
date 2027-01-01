import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { mutation, setupSfc } from './sfcSetup'
import { permissionDiff } from '../permissionDiff'
import { heldRoleOptions, heldRoles } from '../memberRoles'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as capabilityGroups from '../capabilityGroups'

const fakeT = (key: string, params?: { key?: string }) => (params?.key ? `${key}(${params.key})` : key)
const roleRef = (id: number, key: string) => ({ id, key, name: { ar: key, en: key }, type: 'built_in', protected: true })
const summary = (id: number, key: string) => ({ ...roleRef(id, key), description: '', active: true, assignable: true, user_count: 1, version: 'r1' })
const permission = (key: string) => ({ key, domain: key.split('.')[0], label: { ar: key, en: key } })
const source = (id: number, key: string) => ({ role_assignment_id: 100 + id, role: roleRef(id, key), scope: { kind: 'company', id: 1, name: 'Here' }, source: 'assignment' })
const held = (id: number, key: string) => ({ id: 100 + id, role: roleRef(id, key), scope: { kind: 'company', id: 1, name: 'Here' } })

// The user holds inbox_agent, which the plan opens, and hr_manager, whose application it closes.
const user = {
  id: 9, name: 'Sara', version: 'u1', protected: false, allowed_actions: ['assign_roles'],
  assignments: [held(4, 'inbox_agent'), held(7, 'hr_manager')],
  capabilities: [
    { key: 'inbox.conversations.read', sources: [source(4, 'inbox_agent')] },
    { key: 'hr.employees.read', sources: [source(7, 'hr_manager')] },
  ],
}
const catalog = [permission('inbox.conversations.read')]

function form(over: Record<string, unknown> = {}) {
  const update = vi.fn(async (_input: { body: { assignments: { role_id: number }[] } }) => ({}))
  const draft = Vue.ref({ roleIds: [4, 7] })
  const { state } = setupSfc(resolve(import.meta.dirname, '../users/UserAccessForm.vue'), {
    user, roles: [summary(4, 'inbox_agent'), summary(5, 'employee')], permissions: catalog, reloadUser: vi.fn(), ...over,
  }, {
    RoleCheckboxes: {}, CapabilityGroups: {}, permissionDiff, heldRoleOptions, heldRoles, joinList: (items: string[]) => items.join(', '),
    builtinRoleDescription: () => '', accessSaveError: (error: unknown) => error,
    useI18n: () => ({ t: fakeT, te: () => false, locale: Vue.ref('en') }),
    useMe: () => ({ me: Vue.ref({ id: 1, company: { id: 1 } }) }), useAccess: () => ({ can: () => true }),
    useAccessPolicy: () => ({ data: Vue.ref(undefined) }), useUpdateAdminUserAccess: () => mutation(update),
    useAdminRoleDetails: () => ({ data: Vue.ref([
      { ...roleRef(4, 'inbox_agent'), permissions: ['inbox.conversations.read'] },
      { ...roleRef(7, 'hr_manager'), permissions: ['hr.employees.read'] },
    ]), isFetching: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
    useSettingsForm: ({ save }: { save: (values: { roleIds: number[] }, latest: typeof user) => Promise<unknown> }) => ({
      draft, state: Vue.ref({ dirty: true, saving: false, reloading: false, message: '' }),
      save: () => save(draft.value, user), revert: vi.fn(), reload: vi.fn(),
    }),
  })
  return { state, draft, update }
}

describe('a held role of a closed application on the access form of its user', () => {
  it('is offered beside the roles of the plan, marked and clearable', () => {
    const options = form().state.roleOptions.value
    expect(options.map((option: { id: number }) => option.id)).toEqual([4, 5, 7])
    expect(options[0].warning).toBeUndefined()
    expect(options[2]).toMatchObject({ name: { en: 'hr_manager' }, description: ['access.roles.companyScope'], warning: 'access.roles.closedApplication', disabled: false })
  })

  it('is removed by the save once unticked, and is not offered to someone who does not hold it', async () => {
    const { state, draft, update } = form()
    draft.value = { roleIds: [4] }
    await state.saveAccess()
    expect(update.mock.calls[0]![0].body.assignments.map((assignment) => assignment.role_id)).toEqual([4])
    const after = form({ user: { ...user, assignments: [held(4, 'inbox_agent')] } })
    expect(after.state.roleOptions.value.map((option: { id: number }) => option.id)).toEqual([4, 5])
  })

  it('names its permissions as of a closed application among the changes', () => {
    const { state, draft } = form()
    draft.value = { roleIds: [] }
    expect(state.changeGroups.value.map((group: { key: string }) => group.key)).toEqual(['removed'])
    expect(state.changeGroups.value[0].items.map((item: { label: string }) => item.label)).toEqual([
      'inbox.conversations.read', 'access.roles.closedPermission(hr.employees.read)',
    ])
  })
})

describe('the capability groups of a user', () => {
  const groups = (permissions?: typeof catalog) => renderShared(resolve(import.meta.dirname, '../users/CapabilityGroups.vue'), { capabilities: user.capabilities, permissions }, {}, {
    messages: { 'access.roles.closedPermission': 'closed application: {key}', 'access.roles.unknownPermission': 'unavailable' },
    stubs: { ...DEFAULT_STUBS, SharedSubCard: Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) }), SharedStatusBadge: Vue.defineComponent({ props: { label: String }, setup: props => () => Vue.h('i', props.label) }) },
    modules: {
      '@/utils/listFormat': { joinList: (items: string[]) => items.join(', ') },
      '@/components/access/capabilityGroups': capabilityGroups,
      '@/utils/labelFallback': { permissionDomainLabel: (domain: string) => `domain:${domain}` },
    },
  })

  it('name what the catalog does not carry as of a closed application', async () => {
    const html = await groups(catalog)
    expect(html).toContain('domain:inbox')
    expect(html).toContain('>inbox.conversations.read<')
    expect(html).toContain('domain:hr')
    expect(html).toContain('>closed application: hr.employees.read<')
  })

  it('call nothing closed for a reader without the catalog', async () => {
    const html = await groups()
    expect(html).toContain('domain:inbox')
    expect(html).toContain('domain:hr')
    expect(html.match(/>unavailable</g)).toHaveLength(2)
    expect(html).not.toContain('closed application')
  })
})
