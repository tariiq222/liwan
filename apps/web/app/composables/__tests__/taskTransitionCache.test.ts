import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { InfiniteQueryObserver, QueryClient, QueryObserver } from '@tanstack/vue-query'
import type { Task, TaskDetail, TaskState } from '@liwan/contracts'
import { ApiError } from '../useApi'
import { projectKeys } from '../projectKeys'
import { taskKeys, useTransitionTask, useUpdateTask, type TaskListParams } from '../useTasks'

const state = vi.hoisted(() => ({ qc: null as any, mutation: null as any, me: null as any }))
vi.mock('@tanstack/vue-query', async original => ({
  ...await original<any>(), useQueryClient: () => state.qc,
  useMutation: (options: any) => { state.mutation = options; return options },
}))

const row: Task = {
  id: 1, name: 'Task', description_excerpt: '', project: { id: 5, name: 'Project' },
  state: 'in_progress', priority: '0', date_deadline: null, days_remaining: null,
  is_overdue: false, is_closed: false, personal_stage: null, stage: null,
  assignees: [{ id: 1, name: 'Member' }], tags: [], can_write: true, can_approve: true,
  allowed_transitions: ['changes_requested', 'approved', 'waiting', 'done', 'cancelled'],
  subtask_count: 0, subtask_done_count: 0, attachment_count: 0,
}
function detail(overrides: Partial<TaskDetail> = {}): TaskDetail {
  return {
    ...row, state: 'changes_requested', allowed_transitions: ['in_progress', 'approved', 'waiting', 'done', 'cancelled'],
    description_html: '', allocated_hours: 0, age_days: 1, cycle_days: null, subtasks: [],
    depends_on: [], attachments: [], planning_enabled: true, can_manage_dependencies: true,
    milestone: null, created_at: '2026-12-01T00:00:00.000000Z', updated_at: '2026-12-27T00:00:00.000001Z',
    planned_start: null, deliverables: [], allowed_actions: ['read', 'write', 'approve'],
    completion_pending: false, completion_revision: 0, completion_return_note: null,
    completion_policy: 'none', completion_approver: null, completion_blocked_reason: null,
    progress_method: 'binary', percent_complete: 0, ...overrides,
  }
}
const variables = { id: 1, state: 'changes_requested' as TaskState }
const key = taskKeys.list({ closed: false })
const stops: Array<() => void> = []
beforeEach(() => {
  state.qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  state.me = ref({ id: 1, company: { id: 2 } })
  vi.stubGlobal('useMe', () => ({ me: state.me }))
  vi.stubGlobal('useApi', () => ({ $api: vi.fn(async () => detail()) }))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  vi.stubGlobal('useToast', () => ({ add: vi.fn() }))
})
afterEach(() => { stops.splice(0).forEach(stop => stop()); state.qc.clear(); vi.unstubAllGlobals() })
function seed(params: TaskListParams = { closed: false }, value: Task = row, pages = 1) {
  const queryKey = taskKeys.list(params)
  state.qc.setQueryData(queryKey, {
    pages: Array.from({ length: pages }, (_, page) => ({
      items: Array.from({ length: 50 }, (_, index) => ({ ...value, id: page * 50 + index + 1 })), total: pages * 50,
    })), pageParams: Array.from({ length: pages }, (_, index) => index * 50),
  })
  return queryKey
}
function transition() { useTransitionTask(); return state.mutation }
async function begin(mutation: any, input = variables) { return mutation.onMutate?.(input) }
async function succeed(mutation: any, context: any, result = detail(), input = variables) {
  await mutation.onSuccess(result, input, context)
  await mutation.onSettled?.(result, null, input, context)
}

it.each([1, 3])('publishes confirmed open state without replaying %s loaded pages or fetching project names', async pages => {
  seed(undefined, row, pages)
  const before = state.qc.getQueryData(key)
  const reads = vi.fn(async () => ({ items: [], total: 0 }))
  stops.push(new InfiniteQueryObserver(state.qc, { queryKey: key, staleTime: Infinity, initialPageParam: 0, queryFn: reads, getNextPageParam: () => undefined }).subscribe(() => {}))
  const minimal = projectKeys.minimal
  state.qc.setQueryData(minimal, [{ id: 5, name: 'Project' }])
  const projectReads = vi.fn(async () => [])
  stops.push(new QueryObserver(state.qc, { queryKey: minimal, staleTime: Infinity, queryFn: projectReads }).subscribe(() => {}))
  const m = transition(), ctx = await begin(m)
  expect(state.qc.getQueryData(key)).toBe(before)
  await succeed(m, ctx)
  const cached = state.qc.getQueryData(key)
  expect(cached.pages).toHaveLength(pages)
  expect(cached.pageParams).toEqual(pages === 1 ? [0] : [0, 50, 100])
  expect(cached.pages[0].items[0]).toEqual({ ...row, state: 'changes_requested', allowed_transitions: ['in_progress', 'approved', 'waiting', 'done', 'cancelled'] })
  expect(cached.pages[0].total).toBe(pages * 50)
  expect(cached.pages[0].items[1]).toEqual(before.pages[0].items[1])
  expect(cached.pages[0].items[0]).not.toHaveProperty('description_html')
  expect(reads).not.toHaveBeenCalled()
  expect(projectReads).not.toHaveBeenCalled()
  expect(state.qc.getQueryData(taskKeys.detail(1))).toEqual(detail())
})

it('uses the same invariant for other known open-to-open states', async () => {
  seed({ closed: false, mine: false, project_id: 5, sort: 'id asc' }, { ...row, state: 'waiting' })
  const scoped = taskKeys.list({ closed: false, mine: false, project_id: 5, sort: 'id asc' })
  const m = transition(), input = { id: 1, state: 'approved' as const }, ctx = await begin(m, input)
  await succeed(m, ctx, detail({ state: 'approved' }), input)
  expect(state.qc.getQueryState(scoped).isInvalidated).toBe(false)
  expect(state.qc.getQueryData(scoped).pages[0].items[0].state).toBe('approved')
})

it('refreshes active filtered summaries, attention and only affected project derivations', async () => {
  seed()
  const keys = [taskKeys.summary({ closed: false, state: ['changes_requested'] }), ['tasks', 'attention'],
    projectKeys.detail(5), projectKeys.detail(8), projectKeys.stages(5), projectKeys.followers(5), taskKeys.timeline(1)]
  const reads = keys.map(() => vi.fn(async () => ({ revision: 'after' })))
  keys.forEach((queryKey, index) => {
    state.qc.setQueryData(queryKey, { revision: 'before' })
    stops.push(new QueryObserver(state.qc, { queryKey, staleTime: Infinity, queryFn: reads[index] }).subscribe(() => {}))
  })
  const m = transition(), ctx = await begin(m)
  await succeed(m, ctx)
  await vi.waitFor(() => expect(reads.map(read => read.mock.calls.length)).toEqual([1, 1, 1, 0, 1, 0, 1]))
})

it('keeps confirmed caches and project names untouched after a refused transition', async () => {
  seed(); const before = state.qc.getQueryData(key)
  const error = new ApiError(403, 'forbidden', 'Refused')
  vi.stubGlobal('useApi', () => ({ $api: vi.fn().mockRejectedValue(error) }))
  const m = transition(), ctx = await begin(m)
  await expect(m.mutationFn(variables)).rejects.toBe(error)
  await m.onSettled?.(undefined, error, variables, ctx)
  expect(state.qc.getQueryData(key)).toBe(before)
  expect(state.qc.getQueryState(key).isInvalidated).toBe(false)
  expect(state.qc.getQueryData(taskKeys.detail(1))).toBeUndefined()
})

it.each([
  { closed: true }, { closed: false, state: ['in_progress'] }, { closed: false, q: 'Task' },
  { closed: false, assignee: 'me' as const }, { closed: false, priority: ['0'] as const },
  { closed: false, deadline: 'today' as const }, { closed: false, sort: 'write_date desc' },
  { closed: false, sort: 'name asc' }, { closed: false, future_filter: true },
])('conservatively rereads filtered, closed or unknown list %j', async params => {
  const queryKey = seed(params as TaskListParams)
  const before = state.qc.getQueryData(queryKey)
  const m = transition(), ctx = await begin(m)
  await succeed(m, ctx)
  expect(state.qc.getQueryState(queryKey).isInvalidated).toBe(true)
  expect(state.qc.getQueryData(queryKey)).toBe(before)
})

it.each([
  { state: 'done', is_closed: true }, { project: { id: 8, name: 'Other' } },
  { assignees: [{ id: 8, name: 'Other' }] }, { priority: '2' }, { can_write: false },
  { state: 'future_state' },
] as const)('rereads membership, authorization or unknown transition changes %j', async overrides => {
  seed(); const before = state.qc.getQueryData(key)
  const m = transition(), ctx = await begin(m)
  await succeed(m, ctx, detail(overrides as Partial<TaskDetail>))
  expect(state.qc.getQueryState(key).isInvalidated).toBe(true)
  expect(state.qc.getQueryData(key)).toBe(before)
})

it('does not publish an old company response into the new company cache', async () => {
  seed(); const m = transition(), ctx = await begin(m)
  state.me.value = { id: 1, company: { id: 3 } }; state.qc.clear()
  seed(undefined, { ...row, name: 'New company' })
  await succeed(m, ctx)
  expect(state.qc.getQueryData(key).pages[0].items[0].name).toBe('New company')
  expect(state.qc.getQueryState(key).isInvalidated).toBe(false)
  expect(state.qc.getQueryData(taskKeys.detail(1))).toBeUndefined()
})

it('preserves a newer same-task edit instead of replacing it with the transition response', async () => {
  seed(); state.qc.setQueryData(taskKeys.detail(1), detail({ state: 'in_progress' }))
  const m = transition(), ctx = await begin(m)
  useUpdateTask(); const update = state.mutation, input = { id: 1, patch: { name: 'Newer' } }
  const edit = await update.onMutate(input)
  await succeed(m, ctx)
  expect(state.qc.getQueryData(key).pages[0].items[0].name).toBe('Newer')
  expect(state.qc.getQueryData(taskKeys.detail(1)).name).toBe('Newer')
  expect(state.qc.getQueryState(key).isInvalidated).toBe(true)
  update.onError(new Error('refused'), input, edit)
  update.onSettled(undefined, new Error('refused'), input, edit)
})

it('does not overwrite an edit that both started and settled during the transition', async () => {
  seed(); state.qc.setQueryData(taskKeys.detail(1), detail({ state: 'in_progress' }))
  const m = transition(), ctx = await begin(m)
  useUpdateTask(); const update = state.mutation, input = { id: 1, patch: { name: 'Confirmed newer' } }
  const edit = await update.onMutate(input), newer = detail({ name: 'Confirmed newer', state: 'approved' })
  update.onSuccess(newer, input, edit); update.onSettled(newer, null, input, edit)
  await Promise.resolve(); await Promise.resolve()
  await succeed(m, ctx)
  expect(state.qc.getQueryData(taskKeys.detail(1)).name).toBe('Confirmed newer')
  expect(state.qc.getQueryData(key).pages[0].items[0].name).toBe('Confirmed newer')
  expect(state.qc.getQueryState(key).isInvalidated).toBe(true)
})

it.each([{ items: [row], total: 1 }, { pages: [{ total: 1 }], pageParams: [0] }])('falls back for an older or malformed cached list shape %j', async old => {
  state.qc.setQueryData(key, old)
  const m = transition(), ctx = await begin(m)
  await succeed(m, ctx)
  expect(state.qc.getQueryData(key)).toEqual(old)
  expect(state.qc.getQueryState(key).isInvalidated).toBe(true)
})

it('preserves newer bus data and its invalidation when a transition response arrives late', async () => {
  seed(); state.qc.setQueryData(taskKeys.detail(1), detail({ state: 'in_progress' }))
  const m = transition(), ctx = await begin(m)
  const newer = detail({ name: 'Remote', state: 'approved' })
  state.qc.setQueryData(taskKeys.detail(1), newer)
  await state.qc.invalidateQueries({ queryKey: ['tasks', 'list'] })
  await succeed(m, ctx)
  expect(state.qc.getQueryData(taskKeys.detail(1))).toEqual(newer)
  expect(state.qc.getQueryState(taskKeys.detail(1)).isInvalidated).toBe(true)
  expect(state.qc.getQueryState(key).isInvalidated).toBe(true)
})

it('does not trust an in-flight list read or let its older snapshot win', async () => {
  seed()
  let release!: (value: unknown) => void
  const read = vi.fn().mockImplementationOnce(() => new Promise(resolve => { release = resolve }))
    .mockResolvedValue({ pages: [{ items: [{ ...row, state: 'changes_requested' }], total: 1 }], pageParams: [0] })
  const observer = new QueryObserver(state.qc, { queryKey: key, staleTime: Infinity, queryFn: read })
  stops.push(observer.subscribe(() => {}))
  const pending = observer.refetch()
  const m = transition(), ctx = await begin(m)
  await succeed(m, ctx)
  release({ pages: [{ items: [row], total: 1 }], pageParams: [0] })
  await pending
  await vi.waitFor(() => expect(state.qc.getQueryData(key).pages[0].items[0].state).toBe('changes_requested'))
  expect(read).toHaveBeenCalledTimes(2)
})

it('keeps overlapping transitions conservative and does not overwrite the newer confirmed detail', async () => {
  seed(); const m = transition(), first = await begin(m), secondInput = { id: 1, state: 'approved' as const }
  const second = await begin(m, secondInput)
  const newer = detail({ state: 'approved' })
  await succeed(m, second, newer, secondInput)
  await succeed(m, first)
  expect(state.qc.getQueryState(key).isInvalidated).toBe(true)
  expect(state.qc.getQueryData(taskKeys.detail(1))?.state).not.toBe('changes_requested')
})
