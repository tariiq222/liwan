import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { hrLeaveKpiQueries, hrLeaveKpiTiles } from '../../../utils/hrKpis'

function load(path: string, personal: boolean, capabilities = ['hr.leave.read', 'hr.leave.approve'], profileData: unknown = {id:1}, mayDecide = true) {
  const root = resolve(import.meta.dirname, '../../..')
  const componentPath = resolve(root, 'components/hr/LeaveList.vue')
  const filename = componentPath
  const source = readFileSync(filename, 'utf8')
  const descriptor = parse(source, { filename }).descriptor
  const code = compileScript(descriptor, { id: 'leave-scope' }).content.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const route = { path: path.split('?')[0], fullPath: path, query: Object.fromEntries(new URLSearchParams(path.split('?')[1])), hash: '' }
  const response = () => ({ data: Vue.ref({items: [], total: 0}), error: Vue.ref(null), isLoading: Vue.ref(false), isFetching: Vue.ref(false), refetch: vi.fn() })
  // The list asks one page of 25; the KPI tiles each ask one row, so the two are told apart by their limit.
  let requested: any; let balancesEnabled: any; const tileQueries: Array<{params: any; enabled: any}> = []
  const bindings = {
    RecordNumber: {}, hrLeaveBadge: () => ({}), recordNumberHeader: () => ({}), _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref, h: Vue.h,
    useRoute: () => route, useRouter: () => ({ replace: vi.fn() }),
    useI18n: () => ({ t: (key: string) => key, n: String }), useToast: () => ({ add: vi.fn() }), useHrLeaveFormat: () => ({ period: String, days: String }),
    useHydrated: () => Vue.ref(true), useKpiVisibility: () => ({shown: Vue.ref(true)}),
    useAccess: () => ({can: (capability: string) => capabilities.includes(capability), mayDecide: Vue.ref(mayDecide)}),
    useHrLeaveRequests: (params: any, enabled: any) => { if (Vue.toValue(params).limit === 1) tileQueries.push({params, enabled}); else requested = params; return response() },
    hrLeaveKpiQueries, hrLeaveKpiTiles,
    useHrLeaveBalances: (_id: any, enabled: any) => { balancesEnabled = enabled; return response() },
    useMyHrProfile: () => ({ ...response(), data: Vue.ref(profileData) }),
    useCancellationDecision: () => ({isPending: Vue.ref(false)}), useLeaveDecision: () => ({isPending: Vue.ref(false)}), useWithdrawLeaveRequest: () => ({isPending: Vue.ref(false)}),
    returnToQuery: (value: string) => ({returnTo: value}),
  }
  const js = ts.transpileModule(code, { compilerOptions: {target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None} }).outputText
  const component = new Function(...Object.keys(bindings), js)(...Object.values(bindings))
  const state = component.setup({personal}, {expose: () => {}})
  return {state, params: Vue.toValue(requested), balances: Vue.toValue(balancesEnabled), tiles: tileQueries.map(query => ({params: Vue.toValue(query.params), enabled: Vue.toValue(query.enabled)}))}
}

describe('employee leave ownership', () => {
  it('ignores all/pending query scopes in Self-service even for an HR approver', () => {
    for (const scope of ['all','pending']) {
      const loaded = load(`/account/leave?scope=${scope}&employee_id=92`, true)
      expect(loaded.params.scope).toBe('mine')
      expect(loaded.params).not.toHaveProperty('employee_id')
      expect(loaded.state.scopeItems.value).toEqual([])
    }
  })
  it.each(['hr.leave.manage','hr.leave.approve'])('opens the management queue for %s without fetching personal balances', capability => {
    const loaded = load('/hr/leave?scope=mine', false, ['hr.leave.read',capability])
    expect(loaded.params.scope).toBe('pending')
    expect(loaded.balances).toBe(false)
    expect(loaded.state.scopeItems.value.map((item: any) => item.value)).toEqual(['pending','cancellations','all'])
  })
  it('does not offer a leave create action without an employee link', () => {
    const loaded = load('/account/leave', true, ['hr.leave.read','hr.leave.request'], null)
    expect(loaded.state.createTo.value).toBeUndefined()
    expect(loaded.balances).toBe(false)
  })
  it('keeps own withdrawal and cancellation request actions in Self-service, even when backend HR decision flags are true', () => {
    const loaded = load('/account/leave', true)
    const actions = loaded.state.rowActions({id:7,can_approve:true,can_refuse:true,can_cancel:false,can_withdraw:true,can_request_cancellation:true,can_approve_cancellation:true,can_refuse_cancellation:true})
    expect(actions.map((action:any) => action.label)).toEqual(['hr.leave.withdraw','hr.leave.requestCancellation'])
  })
  it('labels direct employee and administrative cancellation for their owning surfaces', () => {
    const leave = { id: 7, can_cancel: true }
    expect(load('/account/leave', true).state.rowActions(leave).map((action:any) => action.label)).toEqual(['hr.leave.cancel'])
    expect(load('/hr/leave', false).state.rowActions(leave).map((action:any) => action.label)).toEqual(['hr.leave.managerCancel'])
  })
  it('links personal and management rows to their corresponding own/detail destinations', () => {
    expect(load('/account/leave?offset=25', true).state.leaveTo({id:7}).path).toBe('/account/leave/7')
    expect(load('/hr/leave?scope=all', false).state.leaveTo({id:7}).path).toBe('/hr/leave/7')
  })
})


describe('leave KPI tiles', () => {
  it('asks the pending and approved counts with one row each beside the 25-row management list', () => {
    const loaded = load('/hr/leave', false)
    expect(loaded.params).toMatchObject({scope: 'pending', limit: 25})
    expect(loaded.tiles).toEqual([
      {params: {scope: 'pending', limit: 1, offset: 0}, enabled: true},
      {params: {scope: 'all', state: ['validate'], limit: 1, offset: 0}, enabled: true},
    ])
  })
  it('asks no tile count in Self-service', () => {
    const loaded = load('/account/leave', true)
    expect(loaded.params).toMatchObject({scope: 'mine', limit: 25})
    expect(loaded.tiles.map(tile => tile.enabled)).toEqual([false, false])
  })
})

it('offers the balances but no grant to a vendor support account', () => {
  const manager = ['hr.leave.read', 'hr.leave.manage']
  const customer = load('/hr/leave', false, manager).state
  expect([customer.canAllocate.value, customer.canGrant.value]).toEqual([true, true])
  const support = load('/hr/leave', false, manager, {id:1}, false).state
  expect([support.canAllocate.value, support.canGrant.value]).toEqual([true, false])
})

it('admin cancellation filter round trips URL without narrowing native approval states', () => {
  const loaded = load('/hr/leave?cancellation_state=pending', false)
  expect(loaded.params.cancellation_state).toBe('pending')
  expect(loaded.state.scopeSelection.value).toBe('cancellations')
})

it('keeps the owning list mounted behind its create panel routes and unmounts on detail/sibling pages', () => {
  expect(load('/account/leave/new', true).state.isListRoute.value).toBe(true)
  expect(load('/account/leave/7', true).state.isListRoute.value).toBe(false)
  expect(load('/hr/leave/allocations/new', false).state.isListRoute.value).toBe(true)
  expect(load('/hr/leave/allocations', false).state.isListRoute.value).toBe(false)
  expect(load('/hr/leave/7', false).state.isListRoute.value).toBe(false)
})
