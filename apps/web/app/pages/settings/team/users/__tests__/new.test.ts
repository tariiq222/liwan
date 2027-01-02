import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { ExistingAccountDetailsSchema } from '@liwan/contracts'
import { describe, expect, it, vi } from 'vitest'
import { setupSfc, mutation } from '../../../../../components/access/__tests__/sfcSetup'
import { heldRoleOptions, heldRoles } from '../../../../../components/access/memberRoles'

class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public field?: string, public details?: Record<string, unknown>) {
    super(message)
  }
}

const pagePath = resolve(import.meta.dirname, '../new.vue')
const idle = () => ({ data: Vue.ref(undefined), isLoading: Vue.ref(false), error: Vue.ref(null) })

function mountUsersNew(over: {
  canGrant?: boolean
  grant?: () => Promise<unknown>
  grantEmployee?: () => Promise<unknown>
  employeeId?: string
  bridgeAvailable?: boolean
  catalog?: unknown[]
  rolePermissions?: string[]
  catalogError?: Error
  stopped?: Vue.Ref<unknown>
} = {}) {
  const modal = {
    next: vi.fn(),
    prev: vi.fn(),
    clearError: vi.fn(),
    jumpToStep: vi.fn(),
    reset: vi.fn(),
  }
  const refetchCatalog = vi.fn()
  const grant = vi.fn(over.grant ?? (async () => ({ id: 5, login: 'noura@example.com' })))
  const grantEmployee = vi.fn(over.grantEmployee ?? (async () => ({ id: 6, login: 'emp@example.com' })))
  const { state } = setupSfc(pagePath, {}, {
    ApiError,
    ExistingAccountDetailsSchema,
    ExistingAccountConfirm: {},
    EmployeeAccountPicker: {},
    RoleCheckboxes: {},
    heldRoleOptions,
    heldRoles,
    owningListBack: () => '/settings/team/users',
    accessErrorMessage: (cause: ApiError) => `mapped:${cause.code}`,
    membershipErrorMessage: (cause: ApiError) => `mapped:${cause.code}`,
    adminListQuery: () => ({}),
    useAccess: () => ({ can: (cap: string) => (cap === 'access.users.grant' ? (over.canGrant ?? true) : true) }),
    useMe: () => ({ me: Vue.ref({ company: { id: 1 } }) }),
    useRoute: () => ({ query: over.employeeId ? { employee_id: over.employeeId } : {}, hash: '' }),
    useRouter: () => ({ resolve: (to: string) => ({ fullPath: to }) }),
    useRecordListPaths: () => Vue.ref(['/settings/team/users']),
    useEmployeeAccountBridge: () => ({ available: Vue.ref(over.bridgeAvailable ?? true) }),
    useAdminRoles: () => ({ ...idle(), data: Vue.ref({ items: [{ id: 4, name: { ar: 'موظف', en: 'Employee' }, active: true, assignable: true }] }) }),
    useAdminPermissionCatalog: () => ({ ...idle(), data: Vue.ref(over.catalog && { items: over.catalog }), error: Vue.ref(over.catalogError ?? null), refetch: refetchCatalog }),
    useAdminRoleDetails: () => ({ ...idle(), data: Vue.ref(over.rolePermissions && [{ id: 4, permissions: over.rolePermissions }]) }),
    useAdminUser: () => ({ ...idle(), data: over.stopped ?? Vue.ref(undefined) }),
    useAdminUserSeats: () => ({ data: Vue.ref({ used: 2, limit: 10, read_only: 0 }) }),
    useGrantAdminAccount: () => mutation(grant),
    useGrantEmployeeAccount: () => mutation(grantEmployee),
    useReactivateAdminUser: () => mutation(vi.fn()),
    useUpdateAdminUserAccess: () => mutation(vi.fn()),
    useAddMembership: () => mutation(vi.fn(async () => ({ id: 21, name: 'نورة' }))),
  })
  state.modalRef.value = modal
  return { state, modal, grant, grantEmployee, refetchCatalog }
}

async function renderPage(state: Record<string, unknown>): Promise<string> {
  const template = parse(readFileSync(pagePath, 'utf8'), { filename: pagePath }).descriptor.template!.content
  const compiled = compileTemplate({ source: template, filename: pagePath, id: pagePath, compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
  const code = ts.transpileModule(compiled.code, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => ({ ...state }), render: new Function('Vue', code)(Vue) }))
  for (const name of new Set([...template.matchAll(/<([A-Z]\w*)/g)].map(match => match[1]!))) {
    app.component(name, Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h(name, attrs, slots.default?.()) }))
  }
  return renderToString(app)
}

describe('/settings/team/users/new stepped flow', () => {
  const stepTag = (markup: string, step: 'account' | 'roles') =>
    markup.match(new RegExp(`<div[^>]*data-testid="settings-user-step-${step}"[^>]*>`))?.[0] ?? ''

  it('defines account -> roles steps when the form is active and hides steps on sent/forbidden states', () => {
    const { state } = mountUsersNew()
    expect(state.showForm.value).toBe(true)
    expect(state.steps.value.map((item: { id: string }) => item.id)).toEqual(['account', 'roles'])

    state.sent.value = { id: 5, email: 'a@example.com', reactivated: false }
    expect(state.showForm.value).toBe(false)

    const forbidden = mountUsersNew({ canGrant: false })
    expect(forbidden.state.showForm.value).toBe(false)
  })

  it('renders only the active step via v-show and switches footer buttons between steps', async () => {
    const { state } = mountUsersNew()
    const onAccount = await renderPage(state)
    expect(stepTag(onAccount, 'account')).not.toContain('display:none')
    expect(stepTag(onAccount, 'roles')).toContain('display:none')
    expect(onAccount).toContain('data-testid="settings-user-cancel"')
    expect(onAccount).not.toContain('data-testid="settings-user-prev"')
    expect(onAccount).toContain('data-testid="settings-user-next"')
    expect(onAccount).not.toContain('data-testid="settings-user-submit"')

    state.step.value = 'roles'
    const onRoles = await renderPage(state)
    expect(stepTag(onRoles, 'account')).toContain('display:none')
    expect(stepTag(onRoles, 'roles')).not.toContain('display:none')
    expect(onRoles).toContain('data-testid="settings-user-prev"')
    expect(onRoles).not.toContain('data-testid="settings-user-next"')
    expect(onRoles).toContain('data-testid="settings-user-submit"')
  })

  it('validates account step independently before roles, and jumps back to account if roles validates with missing identity', () => {
    const { state, modal } = mountUsersNew()
    expect(state.validateStep('account')).toBe(false)
    expect(state.nameError.value).toBe('settings.teamUsers.nameRequired')
    expect(state.loginError.value).toBe('access.users.loginInvalid')
    expect(state.roleError.value).toBeUndefined()

    state.name.value = 'نورة'
    state.login.value = 'noura@example.com'
    expect(state.validateStep('account')).toBe(true)

    expect(state.validateStep('roles')).toBe(false)
    expect(state.roleError.value).toBe('settings.teamUsers.roleRequired')

    state.name.value = ''
    state.selectedRoleIds.value = [4]
    expect(state.validateStep('roles')).toBe(false)
    expect(modal.jumpToStep).toHaveBeenCalledWith('account', { markAsError: true })
  })

  it('advances via modalRef.next() on account step and submits on roles step', async () => {
    const { state, modal, grant } = mountUsersNew()
    state.name.value = 'نورة'
    state.login.value = 'noura@example.com'
    state.selectedRoleIds.value = [4]

    await state.onFormSubmit()
    expect(modal.next).toHaveBeenCalledOnce()
    expect(grant).not.toHaveBeenCalled()

    state.step.value = 'roles'
    await state.onFormSubmit()
    expect(grant).toHaveBeenCalledOnce()
    expect(state.sent.value).toEqual({ id: 5, email: 'noura@example.com', reactivated: false })

    state.inviteAnother()
    expect(state.step.value).toBe('account')
    expect(modal.reset).toHaveBeenCalledWith('account')
  })

  it('jumps to the owning step on server error and renders the error alert outside v-show blocks', async () => {
    const { state, modal } = mountUsersNew({
      grant: async () => { throw new ApiError(409, 'account_exists', 'exists', 'login') },
    })
    state.step.value = 'roles'
    state.name.value = 'نورة'
    state.login.value = 'noura@example.com'
    state.selectedRoleIds.value = [4]

    await state.submit()
    expect(state.errorKey.value).toBe('mapped:account_exists')
    expect(modal.clearError).toHaveBeenCalledOnce()
    expect(modal.jumpToStep).toHaveBeenCalledWith('account', { markAsError: true })
    expect(state.step.value).toBe('account')

    const markup = await renderPage(state)
    expect(markup).toContain('data-testid="settings-user-error"')
    expect(markup.indexOf('data-testid="settings-user-error"')).toBeLessThan(markup.indexOf('data-testid="settings-user-step-account"'))
  })

  it('jumps back to account with an error marker instead of silently returning when submitting on roles with cleared identity', async () => {
    const { state, modal, grant } = mountUsersNew()
    state.step.value = 'roles'
    state.name.value = ''
    state.login.value = ''
    state.selectedRoleIds.value = [4]

    await state.onFormSubmit()
    expect(grant).not.toHaveBeenCalled()
    expect(modal.clearError).toHaveBeenCalledOnce()
    expect(modal.jumpToStep).toHaveBeenCalledWith('account', { markAsError: true })
    expect(state.step.value).toBe('account')
    expect(state.nameError.value).toBe('settings.teamUsers.nameRequired')
    expect(state.loginError.value).toBe('access.users.loginInvalid')
  })
})

const taskCatalog = [{ key: 'tasks.tasks.read', label: { ar: 'قراءة المهام', en: 'Read tasks' } }]

describe('the resulting capabilities', () => {
  it('name the permissions of closed applications as such', () => {
    const { state } = mountUsersNew({ catalog: taskCatalog, rolePermissions: ['tasks.tasks.read', 'hr.employees.read'] })
    expect(state.selectedCapabilities.value).toEqual(['Read tasks', 'access.roles.closedPermission'])
  })

  it('say so when the catalog cannot be read, and read it again', async () => {
    const failure = new Error('down')
    const { state, refetchCatalog } = mountUsersNew({ catalogError: failure, rolePermissions: ['tasks.tasks.read'] })
    expect(state.capabilitiesError.value).toBeNull()
    state.selectedRoleIds.value = [4]
    expect(state.selectedCapabilities.value).toEqual([])
    expect(state.capabilitiesError.value).toBe(failure)
    state.retryCapabilities()
    expect(refetchCatalog).toHaveBeenCalledTimes(1)
    state.step.value = 'roles'
    expect(await renderPage(state)).toContain('access.users.resultingCapabilities')
  })
})

describe('a stopped account that comes back', () => {
  const account = (id: number, ...roles: number[]) => ({
    id, version: `v${id}`, assignments: roles.map(roleId => ({ role: { id: roleId, name: { ar: `r${roleId}`, en: `r${roleId}` }, type: 'built_in' } })),
  })

  it('shows every role it holds, a closed one marked and clearable', async () => {
    const stopped = Vue.ref<unknown>()
    const { state } = mountUsersNew({ stopped })
    stopped.value = account(30, 4, 7)
    await Vue.nextTick()
    expect(state.selectedRoleIds.value).toEqual([4, 7])
    expect(state.availableRoles.value).toMatchObject([{ id: 4 }, { id: 7, warning: 'access.roles.closedApplication', disabled: false }])
  })

  it('takes its roles along when another person is chosen, and keeps what the administrator added', async () => {
    const stopped = Vue.ref<unknown>(undefined)
    const { state } = mountUsersNew({ stopped })
    stopped.value = account(30, 7)
    await Vue.nextTick()
    stopped.value = account(31, 8)
    await Vue.nextTick()
    expect(state.selectedRoleIds.value).toEqual([8])
    state.selectedRoleIds.value = [8, 4]
    stopped.value = undefined
    await Vue.nextTick()
    expect(state.selectedRoleIds.value).toEqual([4])
  })
})
