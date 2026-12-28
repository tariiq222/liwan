import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { hrLeaveDecisionFeedback } from '../../../utils/hrLeaveDecisionFeedback'

// A direct manager: the server says they may decide this row, and they hold no `hr.leave.approve`.
const leave = (allowed: boolean) => ({ id: 7, employee: { id: 4, name: 'Sara' }, leave_type: { id: 2, name: 'Annual' }, state: 'confirm', can_approve: allowed, can_refuse: allowed, can_cancel: false, can_withdraw: false, can_request_cancellation: false, can_approve_cancellation: false, can_refuse_cancellation: false, cancellation: null })

function setup(file: string, personal: boolean, bindings: Record<string, unknown>) {
  const filename = resolve(import.meta.dirname, '..', file)
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const script = compileScript(descriptor, { id: 'decision-test' }).content.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const code = ts.transpileModule(script, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
  const all = {
    _defineComponent: Vue.defineComponent, ref: Vue.ref, computed: Vue.computed, watch: Vue.watch, h: Vue.h,
    useI18n: () => ({ t: String, n: String }), useAccess: () => ({ can: () => false, canPersonal: () => false }),
    useHydrated: () => Vue.ref(true), useHrLeaveFormat: () => ({ period: String, days: String }),
    useToast: () => ({ add: vi.fn() }), hrLeaveDecisionFeedback, ...bindings,
  }
  const component = new Function(...Object.keys(all), code)(...Object.values(all))
  return component.setup({ personal }, { expose: () => {} })
}
const query = (data: unknown) => ({ data: Vue.ref(data), error: Vue.ref(null), isLoading: Vue.ref(false), isFetching: Vue.ref(false), refetch: vi.fn() })
const mutation = () => ({ isPending: Vue.ref(false), mutateAsync: vi.fn() })
const writes = { useLeaveDecision: mutation, useCancellationDecision: mutation, useWithdrawLeaveRequest: mutation }

function recordButtons(allowed: boolean, personal = false) {
  const state = setup('LeaveRecord.vue', personal, {
    ...writes, useLeaveApprovalDecision: mutation,
    useRoute: () => ({ params: { leaveId: '7' }, query: {}, hash: '' }), useMe: () => ({ me: Vue.ref(null) }),
    useHrLeaveRequest: () => query(leave(allowed)), useMyHrLeaveRequest: () => query(leave(allowed)),
    useHrLeaveApproval: () => query(undefined), ApiError: Error,
  })
  return [state.canApprove.value, state.canRefuse.value]
}

function listActions(allowed: boolean, personal = false) {
  const state = setup('LeaveList.vue', personal, {
    ...writes,
    useRoute: () => ({ path: personal ? '/account/leave' : '/hr/leave', query: {}, hash: '' }), useRouter: () => ({ replace: vi.fn() }),
    useKpiVisibility: () => ({ shown: Vue.ref(false) }), useMyHrProfile: () => query(null),
    useHrLeaveRequests: () => query(undefined), useHrLeaveBalances: () => query(undefined),
    hrLeaveKpiQueries: () => ({}), hrLeaveKpiTiles: () => [], RecordNumber: {}, recordNumberHeader: String,
  })
  return state.rowActions(leave(allowed)).map((action: { label: string }) => action.label)
}

describe('leave approve and refuse buttons', () => {
  it('follow the record row without the approve capability', () => {
    expect(recordButtons(true)).toEqual([true, true])
    expect(recordButtons(false)).toEqual([false, false])
    expect(recordButtons(true, true)).toEqual([false, false])
  })

  it('follow the list row without the approve capability', () => {
    expect(listActions(true)).toEqual(['hr.leave.approve', 'hr.leave.refuse'])
    expect(listActions(false)).toEqual([])
    expect(listActions(true, true)).toEqual([])
  })
})

describe('leave decisions on a stale page', () => {
  class Conflict extends Error { status = 409 }
  const staleWrites = () => {
    const mutateAsync = vi.fn().mockRejectedValue(new Conflict())
    return { mutateAsync, bindings: { useLeaveDecision: () => ({ isPending: Vue.ref(false), mutateAsync }), ApiError: Conflict } }
  }

  it('sends the state the record showed when the refusal opened, then reports the conflict and reloads', async () => {
    const { mutateAsync, bindings } = staleWrites()
    const record = query(leave(true))
    const state = setup('LeaveRecord.vue', false, {
      ...writes, useLeaveApprovalDecision: mutation, ...bindings,
      useRoute: () => ({ params: { leaveId: '7' }, query: {}, hash: '' }), useMe: () => ({ me: Vue.ref(null) }),
      useHrLeaveRequest: () => record, useMyHrLeaveRequest: () => record, useHrLeaveApproval: () => query(undefined),
    })
    state.beginConfirm('refuse')
    record.data.value = { ...leave(true), state: 'validate1' }
    await state.onConfirm('No cover')
    expect(mutateAsync).toHaveBeenCalledWith({ id: 7, decision: 'refuse', state: 'confirm', reason: 'No cover', mine: false })
    expect(state.decisionError.value).toBe('hr.leave.cancellationConflict')
    expect(state.confirming.value).toBeNull()
    expect(record.refetch).toHaveBeenCalled()
  })

  it('approves the state shown now, not the one an open refusal captured', async () => {
    const { mutateAsync, bindings } = staleWrites()
    const record = query(leave(true))
    const state = setup('LeaveRecord.vue', false, {
      ...writes, useLeaveApprovalDecision: mutation, ...bindings,
      useRoute: () => ({ params: { leaveId: '7' }, query: {}, hash: '' }), useMe: () => ({ me: Vue.ref(null) }),
      useHrLeaveRequest: () => record, useMyHrLeaveRequest: () => record, useHrLeaveApproval: () => query(undefined),
    })
    state.beginConfirm('refuse')
    record.data.value = { ...leave(true), state: 'validate1' }
    await state.decide('approve')
    expect(mutateAsync).toHaveBeenCalledWith({ id: 7, decision: 'approve', state: 'validate1', reason: undefined, mine: false })
  })

  it('keeps the refusal open after a conflict while the caller may still review', async () => {
    const { bindings } = staleWrites()
    const record = query(leave(true))
    const approval = query({ can_review: true, revision: 2 })
    const state = setup('LeaveRecord.vue', false, {
      ...writes, ...bindings,
      useLeaveApprovalDecision: () => ({ isPending: Vue.ref(false), mutateAsync: vi.fn().mockRejectedValue(new Conflict()) }),
      useRoute: () => ({ params: { leaveId: '7' }, query: {}, hash: '' }), useMe: () => ({ me: Vue.ref(null) }),
      useHrLeaveRequest: () => record, useMyHrLeaveRequest: () => record, useHrLeaveApproval: () => approval,
    })
    state.beginConfirm('refuse')
    await state.onConfirm('No cover')
    expect(approval.refetch).toHaveBeenCalled()
    expect(state.confirming.value).toBe('refuse')
  })

  it('sends the row state from the list, then reports the conflict and reloads', async () => {
    const { mutateAsync, bindings } = staleWrites()
    const requests = query(undefined)
    const state = setup('LeaveList.vue', false, {
      ...writes, ...bindings,
      useRoute: () => ({ path: '/hr/leave', query: {}, hash: '' }), useRouter: () => ({ replace: vi.fn() }),
      useKpiVisibility: () => ({ shown: Vue.ref(false) }), useMyHrProfile: () => query(null),
      useHrLeaveRequests: () => requests, useHrLeaveBalances: () => query(undefined),
      hrLeaveKpiQueries: () => ({}), hrLeaveKpiTiles: () => [], RecordNumber: {}, recordNumberHeader: String,
    })
    await state.decide(leave(true), 'approve')
    expect(mutateAsync).toHaveBeenCalledWith({ id: 7, decision: 'approve', state: 'confirm', reason: undefined, mine: false })
    expect(state.decisionError.value).toBe('hr.leave.cancellationConflict')
    expect(requests.refetch).toHaveBeenCalled()
  })
})

describe('leave decision feedback and 403 recovery', () => {
  class HttpError extends Error {
    constructor(public status: number, message: string) { super(message) }
  }

  function recordView(options: { decision?: ReturnType<typeof vi.fn>; approvalDecision?: ReturnType<typeof vi.fn>; approvalData?: unknown } = {}) {
    const toastAdd = vi.fn()
    const record = query(leave(true))
    const approval = query(options.approvalData)
    const state = setup('LeaveRecord.vue', false, {
      ...writes,
      useLeaveDecision: () => ({ isPending: Vue.ref(false), mutateAsync: options.decision ?? vi.fn() }),
      useLeaveApprovalDecision: () => ({ isPending: Vue.ref(false), mutateAsync: options.approvalDecision ?? vi.fn() }),
      useRoute: () => ({ params: { leaveId: '7' }, query: {}, hash: '' }), useMe: () => ({ me: Vue.ref(null) }),
      useHrLeaveRequest: () => record, useMyHrLeaveRequest: () => record, useHrLeaveApproval: () => approval,
      useToast: () => ({ add: toastAdd }), ApiError: HttpError,
    })
    return { state, toastAdd, record, approval }
  }

  function listView(decision = vi.fn()) {
    const toastAdd = vi.fn()
    const requests = query(undefined)
    const state = setup('LeaveList.vue', false, {
      ...writes,
      useLeaveDecision: () => ({ isPending: Vue.ref(false), mutateAsync: decision }),
      useRoute: () => ({ path: '/hr/leave', query: {}, hash: '' }), useRouter: () => ({ replace: vi.fn() }),
      useKpiVisibility: () => ({ shown: Vue.ref(false) }), useMyHrProfile: () => query(null),
      useHrLeaveRequests: () => requests, useHrLeaveBalances: () => query(undefined),
      hrLeaveKpiQueries: () => ({}), hrLeaveKpiTiles: () => [], RecordNumber: {}, recordNumberHeader: String,
      useToast: () => ({ add: toastAdd }), ApiError: HttpError,
    })
    return { state, toastAdd, requests }
  }

  it.each([
    ['approve', 'validate', 'hr.leave.decided.final'],
    ['approve', 'validate1', 'hr.leave.decided.waitsForHr'],
    ['refuse', 'refuse', 'hr.leave.decided.refused'],
  ] as const)('toasts the returned state on LeaveRecord for %s -> %s', async (kind, returnedState, key) => {
    const { state, toastAdd } = recordView({ decision: vi.fn().mockResolvedValue({ ...leave(false), state: returnedState }) })
    await state.decide(kind, kind === 'refuse' ? 'No cover' : undefined)
    expect(toastAdd).toHaveBeenCalledTimes(1)
    expect(toastAdd).toHaveBeenCalledWith({ title: key, color: 'success' })
  })

  it.each([
    ['approve', 'done', 'hr.leave.decided.final'],
    ['approve', 'pending', 'hr.leave.decided.waitsForNextStage'],
    ['refuse', 'rejected', 'hr.leave.decided.refused'],
  ] as const)('toasts the workflow approval state on LeaveRecord for %s -> %s', async (kind, returnedState, key) => {
    const { state, toastAdd } = recordView({
      approvalData: { request_id: 9, state: 'pending', revision: 1, can_review: true, steps: [] },
      approvalDecision: vi.fn().mockResolvedValue({ request_id: 9, state: returnedState, revision: 2, can_review: false, steps: [] }),
    })
    await state.decide(kind, kind === 'refuse' ? 'No cover' : undefined)
    expect(toastAdd).toHaveBeenCalledTimes(1)
    expect(toastAdd).toHaveBeenCalledWith({ title: key, color: 'success' })
  })

  it.each([
    ['approve', 'validate', 'hr.leave.decided.final'],
    ['approve', 'validate1', 'hr.leave.decided.waitsForHr'],
    ['refuse', 'refuse', 'hr.leave.decided.refused'],
  ] as const)('toasts the returned state on LeaveList for %s -> %s', async (kind, returnedState, key) => {
    const { state, toastAdd } = listView(vi.fn().mockResolvedValue({ ...leave(false), state: returnedState }))
    await state.decide(leave(true), kind, kind === 'refuse' ? 'No cover' : undefined)
    expect(toastAdd).toHaveBeenCalledTimes(1)
    expect(toastAdd).toHaveBeenCalledWith({ title: key, color: 'success' })
  })

  it('does not toast on cancel or on an error in either component', async () => {
    const recCancel = recordView({ decision: vi.fn().mockResolvedValue({ ...leave(false), state: 'cancel' }) })
    await recCancel.state.decide('cancel', 'Changed plans')
    expect(recCancel.toastAdd).not.toHaveBeenCalled()

    const listCancel = listView(vi.fn().mockResolvedValue({ ...leave(false), state: 'cancel' }))
    await listCancel.state.decide(leave(true), 'cancel', 'Changed plans')
    expect(listCancel.toastAdd).not.toHaveBeenCalled()

    const recErr = recordView({ decision: vi.fn().mockRejectedValue(new HttpError(422, 'Cannot decide')) })
    await recErr.state.decide('approve')
    expect(recErr.toastAdd).not.toHaveBeenCalled()
    expect(recErr.state.decisionError.value).toBe('Cannot decide')

    const listErr = listView(vi.fn().mockRejectedValue(new HttpError(422, 'Cannot decide')))
    await listErr.state.decide(leave(true), 'approve')
    expect(listErr.toastAdd).not.toHaveBeenCalled()
    expect(listErr.state.decisionError.value).toBe('Cannot decide')
  })

  it('refetches the record and closes confirmation on a 403 without toasting', async () => {
    const { state, toastAdd, record, approval } = recordView({
      decision: vi.fn().mockRejectedValue(new HttpError(403, 'Not allowed')),
    })
    state.beginConfirm('refuse')
    await state.onConfirm('No cover')
    expect(toastAdd).not.toHaveBeenCalled()
    expect(state.decisionError.value).toBe('Not allowed')
    expect(state.confirming.value).toBeNull()
    expect(record.refetch).toHaveBeenCalled()
    expect(approval.refetch).toHaveBeenCalled()
  })

  it('refetches the list and clears confirmation on a 403 without toasting', async () => {
    const { state, toastAdd, requests } = listView(vi.fn().mockRejectedValue(new HttpError(403, 'Not allowed')))
    state.refusing.value = leave(true)
    await state.decide(leave(true), 'refuse', 'No cover')
    expect(toastAdd).not.toHaveBeenCalled()
    expect(state.decisionError.value).toBe('Not allowed')
    expect(state.refusing.value).toBeNull()
    expect(requests.refetch).toHaveBeenCalled()
  })
})
