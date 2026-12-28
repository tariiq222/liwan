import { resolve } from 'node:path'
import * as Vue from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared, pageStateStub } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer, type HostApp } from '@liwan/ui/test/helpers/hostRenderer'
import { ApiError } from '../../../composables/useApi'
import { useEmployeeAccountBridge } from '../../../composables/useEmployeeAccounts'

const employee = { id: 7, name: 'Employee', active: true, user_id: null, access: null }
const query = (data: unknown = undefined) => ({ data: Vue.ref(data), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() })
const mutation = () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false), error: Vue.ref(null), reset: vi.fn() })
const Pass = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('section', [slots.actions?.(), slots.default?.(), slots.aside?.()]) })
const component = { __esModule: true, default: Pass }
const mounted: HostApp[] = []
let identity: Vue.Ref<{ capabilities: string[]; platform: { readable_features: string[]; writable_features: string[] } }>

beforeEach(() => {
  identity = Vue.ref({ capabilities: ['access.users.grant'], platform: { readable_features: ['hr.enabled'], writable_features: ['hr.enabled'] } })
  vi.stubGlobal('useMe', () => ({ me: identity }))
  vi.stubGlobal('useAccess', () => ({ can: (key: string) => identity.value.capabilities.includes(key) }))
})
afterEach(() => { for (const app of mounted.splice(0)) app.unmount(); vi.unstubAllGlobals() })

function mountPage(access = false, { hydrated = Vue.ref(true), userId = null as number | null, employeeId = '7', error = null as ApiError | null } = {}) {
  const candidates = query(error ? undefined : { items: [{ ...employee, user_id: userId }], total: 1 })
  const candidateError = Vue.ref(error)
  let candidateEnabled: Vue.MaybeRefOrGetter<boolean> = true
  const navigateTo = vi.fn()
  const page = loadShared(resolve(import.meta.dirname, access ? '../employees/[employeeId]/access.vue' : '../employees/[employeeId].vue'), {
    globals: {
      useRoute: () => ({ params: { employeeId }, path: `/hr/employees/${employeeId}${access ? '/access' : ''}`, query: {}, hash: '' }),
      useRecordListPaths: () => Vue.ref(['/hr']),
      useAccess: () => ({ can: (key: string) => identity.value.capabilities.includes(key), mayDecide: Vue.ref(true) }),
      useHrSettlement: query, useHrEosEstimate: query, useSaveHrSettlement: mutation, useConfirmHrSettlement: mutation,
      usePayrollConflict: () => ({ failure: Vue.ref(null), conflict: Vue.ref(false), reloading: Vue.ref(false), reloadFailure: Vue.ref(null), reload: () => undefined }),
      useMe: () => ({ me: identity }), useHydrated: () => hydrated, navigateTo, ApiError,
    },
    modules: {
      '@/composables/useApi': { ApiError },
      '@/composables/useEmployeeAccounts': {
        useEmployeeAccountBridge,
        useEmployeeAccountCandidates: (_params: unknown, enabled: Vue.MaybeRefOrGetter<boolean> = true) => {
          candidateEnabled = enabled
          return { ...candidates, error: candidateError }
        },
      },
      '@/utils/recordListOrigin': { owningListBack: () => '/hr', recordChildTo: (path: string) => path },
      '@/modules/hr/navigation': { EMPLOYEE_LIST_PATHS: ['/hr'] },
      '@/utils/hrAccessBadge': { hrAccessBadge: () => ({ tone: 'neutral', labelKey: 'account' }) },
      '@/components/hr/EmployeeCard.vue': component,
      '@/components/hr/EmployeeProperties.vue': component,
      '@liwan/ui/app/utils/formatDate': { formatDate: String },
      '@/utils/payrollErrors': { payrollErrorMessage: () => '' },
      '@/components/hr/payroll/EosSettlementSection.vue': component,
      '@/composables/useHrDepartures': { useHrEmployeeDeparture: query },
      '@/components/hr/payroll/CompensationSection.vue': component,
      '@/composables/useHrPayrollCompensation': { useHrCompensation: query },
      '@/composables/useHrEmployees': { useHrEmployee: () => query({ ...employee, user_id: userId }), useArchiveHrEmployee: mutation, useUnarchiveHrEmployee: mutation },
    },
  })
  const root = createHostNode()
  const app = hostRenderer.createApp({ render: () => Vue.h(page) })
  for (const [name, stub] of Object.entries({ ...DEFAULT_STUBS, SharedRecordPage: Pass, SharedPageContainer: Pass, SharedPageHeader: Pass, SharedRowActions: Pass, SharedPageState: pageStateStub, SharedForbiddenState: loadShared('ForbiddenState') })) app.component(name, stub)
  app.mount(root)
  mounted.push(app)
  return { root, candidates, candidateEnabled: () => Vue.toValue(candidateEnabled), navigateTo }
}

const grantAction = (root: ReturnType<typeof createHostNode>) => findNode(root, node => node.props['data-testid'] === 'hr-employee-grant-access')

describe('employee grant access follows the HR write gate', () => {
  it('hides the grant action when HR is readable but not writable, even with the grant capability', () => {
    identity.value.platform.writable_features = []
    expect(grantAction(mountPage().root)).toBeUndefined()
  })

  it('keeps the eligible action disabled before hydration, then enables its link', async () => {
    const hydrated = Vue.ref(false)
    const { root } = mountPage(false, { hydrated })
    const action = grantAction(root)!
    expect(action.props.disabled).toBe(true)
    const preventDefault = vi.fn()
    ;(action.props.onClick as (event: { preventDefault: () => void }) => void)({ preventDefault })
    expect(preventDefault).toHaveBeenCalledOnce()
    hydrated.value = true
    await Vue.nextTick()
    expect(grantAction(root)?.props.disabled).toBe(false)
    expect(grantAction(root)?.props.to).toBe('/hr/employees/7/access')
    preventDefault.mockClear()
    ;(grantAction(root)!.props.onClick as (event: { preventDefault: () => void }) => void)({ preventDefault })
    expect(preventDefault).not.toHaveBeenCalled()
  })

  it.each([false, true])('denies a read-only deep link with cached candidates before hydration=%s', (hydrated) => {
    identity.value.platform.writable_features = []
    const view = mountPage(true, { hydrated: Vue.ref(hydrated) })
    expect(view.candidateEnabled()).toBe(false)
    expect(view.navigateTo).not.toHaveBeenCalled()
    expect(findNode(view.root, node => node.props['data-slot'] === 'forbidden-state')).toBeDefined()
  })

  it('does not offer or redirect a grant without the grant capability', () => {
    identity.value.capabilities = []
    expect(grantAction(mountPage().root)).toBeUndefined()
    const view = mountPage(true)
    expect(view.candidateEnabled()).toBe(false)
    expect(view.navigateTo).not.toHaveBeenCalled()
  })

  it('waits for writable access before redirecting an already-cached candidate', async () => {
    identity.value.platform.writable_features = []
    const view = mountPage(true)
    expect(view.navigateTo).not.toHaveBeenCalled()
    view.candidates.data.value = { items: [employee], total: 1 }
    await Vue.nextTick()
    expect(view.navigateTo).not.toHaveBeenCalled()
    identity.value.platform.writable_features = ['hr.enabled']
    await Vue.nextTick()
    expect(view.candidateEnabled()).toBe(true)
    expect(view.navigateTo).toHaveBeenCalledOnce()
  })

  it('does not offer a grant action for an employee who already has an account', () => {
    expect(grantAction(mountPage(false, { userId: 19 }).root)).toBeUndefined()
  })

  it.each([null, 19])('redirects an eligible employee with account %s to the existing account destination', (userId) => {
    const view = mountPage(true, { userId })
    expect(view.candidateEnabled()).toBe(true)
    expect(view.navigateTo).toHaveBeenCalledWith(userId ? `/settings/team/users/${userId}` : { path: '/settings/team/users/new', query: { employee_id: '7' } }, { replace: true })
  })

  it('preserves invalid-id denial without fetching or redirecting', () => {
    const view = mountPage(true, { employeeId: 'invalid' })
    expect(view.candidateEnabled()).toBe(false)
    expect(view.navigateTo).not.toHaveBeenCalled()
    const state = findNode(view.root, node => node.props['data-testid'] === 'page-state-error')
    expect(state?.props.error).toMatchObject({ status: 404, code: 'not_found' })
  })

  it('preserves a server refusal when the candidate query has no data', () => {
    const view = mountPage(true, { error: new ApiError(403, 'forbidden', 'Denied') })
    expect(view.navigateTo).not.toHaveBeenCalled()
    expect(findNode(view.root, node => node.props['data-testid'] === 'page-state-error')?.props.error).toMatchObject({ status: 403, code: 'forbidden' })
  })
})
