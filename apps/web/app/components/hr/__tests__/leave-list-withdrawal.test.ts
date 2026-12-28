import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import manifest from '../../../modules/hr/manifest'
import { settingsActiveGroup, settingsPartPath } from '../../../composables/nav/settingsSections'

const transpile = (code: string) => ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
function component(file: string, bindings: Record<string, unknown>) {
  const filename = resolve(import.meta.dirname, file)
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const script = compileScript(descriptor, { id: 'leave-actions' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const loaded = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
  const state = loaded.setup({ personal: false }, { expose: () => {} })
  return { state, descriptor, filename }
}
class ApiError extends Error {
  constructor(public status: number, message: string) { super(message) }
}
const leave = { id: 7, state: 'confirm', can_withdraw: true }
function list() {
  const mutate = vi.fn(), refetch = vi.fn().mockResolvedValue(undefined)
  const query = () => ({ data: Vue.ref({ items: [], total: 0 }), error: Vue.ref(null), isLoading: Vue.ref(false), isFetching: Vue.ref(false), refetch })
  const mutation = () => ({ isPending: Vue.ref(false), mutateAsync: vi.fn() })
  const hydrated = Vue.ref(true)
  const { state } = component('../LeaveList.vue', {
    _defineComponent: Vue.defineComponent, ref: Vue.ref, computed: Vue.computed, h: Vue.h,
    RecordNumber: {}, recordNumberHeader: vi.fn(), hrLeaveBadge: vi.fn(), returnToQuery: vi.fn(),
    useRoute: () => ({ path: '/hr/leave', query: {}, hash: '' }), useRouter: () => ({ replace: vi.fn() }),
    useI18n: () => ({ t: String, n: String }), useToast: () => ({ add: vi.fn() }), useHrLeaveFormat: () => ({ period: String, days: String }),
    useHydrated: () => hydrated, useKpiVisibility: () => ({ shown: Vue.ref(false) }),
    useAccess: () => ({ can: () => true, canPersonal: () => true, mayDecide: Vue.ref(true) }),
    useMyHrProfile: query, useHrLeaveRequests: query, useHrLeaveBalances: query,
    useLeaveDecision: mutation, useCancellationDecision: mutation,
    useWithdrawLeaveRequest: () => ({ isPending: Vue.ref(false), mutateAsync: mutate }),
    hrLeaveKpiQueries: () => ({ pending: {}, approved: {} }), hrLeaveKpiTiles: () => [], ApiError,
  })
  state.withdrawing.value = leave
  state.cancelling.value = { id: 8 }
  state.refusing.value = { id: 9 }
  state.cancellationReview.value = { leave: { id: 10 }, kind: 'approveCancellation' }
  return { state, mutate, refetch, hydrated }
}

describe('leave list withdrawal recovery', () => {
  it('closes only the stale withdrawal on 409 and refreshes once while retaining the conflict message', async () => {
    const { state, mutate, refetch } = list()
    const cancelling = state.cancelling.value, refusing = state.refusing.value, review = state.cancellationReview.value
    mutate.mockRejectedValue(new ApiError(409, 'stale request'))
    await state.withdraw(leave)
    expect(state.withdrawing.value).toBeNull()
    expect(state.cancelling.value).toBe(cancelling)
    expect(state.refusing.value).toBe(refusing)
    expect(state.cancellationReview.value).toBe(review)
    expect(refetch).toHaveBeenCalledTimes(1)
    expect(state.decisionError.value).toBe('hr.leave.cancellationConflict')
  })
  it('keeps a nonconflict failure retryable and preserves other confirmations', async () => {
    const { state, mutate, refetch } = list()
    const confirmations = [state.withdrawing.value, state.cancelling.value, state.refusing.value, state.cancellationReview.value]
    mutate.mockRejectedValueOnce(new ApiError(422, 'Withdrawal refused')).mockResolvedValueOnce(undefined)
    await state.withdraw(leave)
    expect([state.withdrawing.value, state.cancelling.value, state.refusing.value, state.cancellationReview.value]).toEqual(confirmations)
    expect(state.decisionError.value).toBe('Withdrawal refused')
    expect(refetch).not.toHaveBeenCalled()
    await state.withdraw(leave)
    expect(mutate).toHaveBeenCalledTimes(2)
    expect(state.withdrawing.value).toBeNull()
    expect(state.decisionError.value).toBe('')
  })
  it('preserves the first-click hydration guard', async () => {
    const { state, mutate, hydrated } = list()
    hydrated.value = false
    await state.withdraw(leave)
    expect(mutate).not.toHaveBeenCalled()
    expect(state.withdrawing.value).not.toBeNull()
  })
})

describe('leave approval editor return', () => {
  it('uses the manifest leave tab and anchor for header, cancel and saved return', () => {
    const navigate = vi.fn()
    const { state, descriptor, filename } = component('../../../pages/settings/apps/hr/leave-approval/edit.vue', {
      _defineComponent: Vue.defineComponent, ref: Vue.ref, computed: Vue.computed,
      OperationProcessSchema: { nullable: () => ({}) }, ProcessForm: {}, hrLeaveKeys: { approvalProcess: ['hr', 'leave', 'approval'] },
      useApi: () => ({ $api: vi.fn() }), useI18n: () => ({ t: String }), useQueryClient: () => ({}),
      useMe: () => ({ me: Vue.ref({ company: { id: 3 } }) }),
      useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(null) }),
      useQuery: () => ({ data: Vue.ref({ id: 2 }), error: Vue.ref(null), isPending: Vue.ref(false) }),
    })
    const page = { ...manifest.settings!, within: manifest.settings!.to }
    const target = settingsPartPath(page, page.parts.find(part => part.id === 'leave')!)
    expect(state.backTo).toBe(target)
    const url = new URL(state.backTo, 'https://liwan.test')
    expect(url.searchParams.get('area')).toBeNull()
    expect(url.searchParams.get('tab')).toBe('leave')
    expect(url.hash).toBe('#leave')
    expect(settingsActiveGroup(page.groups!, url.hash, 'payroll')).toBe('leave')
    expect(settingsActiveGroup(page.groups!, '', url.searchParams.get('tab'))).toBe('leave')
    const template = compileTemplate({ source: descriptor.template!.content, filename, id: 'leave-actions', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
    const render = new Function('Vue', transpile(template.code))(Vue)
    const warning = vi.spyOn(console, 'warn').mockImplementation(() => {})
    try {
      const root = render(Vue.proxyRefs({ ...state, navigateTo: navigate }), [])
      const children = Array.isArray(root.children) ? root.children : root.children.default()
      expect(children[0].props['back-to']).toBe(target)
      const content = children[1].children
      const form = (Array.isArray(content) ? content : content.default())[1]
      expect(form.props['back-to']).toBe(target)
      form.props.onSaved()
      expect(navigate).toHaveBeenCalledWith(target)
    } finally { warning.mockRestore() }
  })
})
