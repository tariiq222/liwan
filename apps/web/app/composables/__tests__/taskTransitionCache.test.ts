import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { InfiniteQueryObserver, QueryClient, QueryObserver } from '@tanstack/vue-query'
import type { Task, TaskDetail, TaskState } from '@liwan/contracts'
import { ApiError } from '../useApi'
import { projectKeys } from '../projectKeys'
import { setBusQueryClient, useBus } from '../useBus'
import { clearTaskWriteAcknowledgements, reconcileTaskWriteEvent, taskKeys, useTask, useTasks, useTransitionTask, useUpdateTask, type TaskListParams } from '../useTasks'

const state = vi.hoisted(() => ({ qc: null as any, mutation: null as any, me: null as any, query: null as any }))
vi.mock('@tanstack/vue-query', async original => ({
  ...await original<any>(), useQueryClient: () => state.qc,
  useMutation: (options: any) => { state.mutation = options; return options },
  useQuery: (options: any) => { state.query = options; return options },
  useInfiniteQuery: (options: any) => { state.query = options; return options },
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
    depends_on: [], attachments: [], planning_enabled: true, can_read_project: true, can_manage_dependencies: true,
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

it('preserves the age of an inactive list after replacing one confirmed row', async () => {
  seed(); const data = state.qc.getQueryData(key)
  state.qc.setQueryData(key, data, { updatedAt: 1000 })
  const m = transition(), ctx = await begin(m)
  await succeed(m, ctx)
  expect(state.qc.getQueryState(key).dataUpdatedAt).toBe(1000)
})

it.each(['patch first', 'transition first'])('reconciles overlapping PATCH and transition after both responses (%s)', async order => {
  seed(); state.qc.setQueryData(taskKeys.detail(1), detail({ state: 'in_progress' }))
  const server = detail({ name: 'Renamed' })
  const serverRow = { ...row, name: 'Renamed', state: server.state, allowed_transitions: server.allowed_transitions }
  vi.stubGlobal('computed', (await import('vue')).computed)
  vi.stubGlobal('useApi', () => ({ $api: vi.fn(async (path: string) => path === '/api/v1/tasks' ? { items: [serverRow], total: 1 } : server) }))
  // Real query functions preserve pending edit overlays during fallback reads.
  useTasks(ref({ closed: false })); const listQuery = state.query
  useTask(ref(1)); const detailQuery = state.query
  const listRead = vi.fn(async (context: any) => ({ pages: [await listQuery.queryFn({ ...context, pageParam: 0 })], pageParams: [0] }))
  stops.push(new QueryObserver(state.qc, { queryKey: key, staleTime: Infinity, queryFn: listRead }).subscribe(() => {}))
  stops.push(new QueryObserver(state.qc, { queryKey: taskKeys.detail(1), staleTime: Infinity, queryFn: detailQuery.queryFn }).subscribe(() => {}))
  useUpdateTask(); const patch = state.mutation, input = { id: 1, patch: { name: 'Renamed' } }, edit = await patch.onMutate(input)
  const m = transition(), ctx = await begin(m)
  const finishPatch = async () => {
    const stale = detail({ name: 'Renamed', state: 'in_progress', updated_at: '2026-12-27T00:00:00.000000Z' })
    patch.onSuccess(stale, input, edit); patch.onSettled(stale, null, input, edit)
    await Promise.resolve(); await Promise.resolve()
  }
  if (order === 'patch first') await finishPatch()
  await succeed(m, ctx)
  await vi.waitFor(() => expect(state.qc.getQueryData(taskKeys.detail(1)).state).toBe('changes_requested'))
  if (order === 'transition first') await finishPatch()
  await vi.waitFor(() => {
    expect(state.qc.getQueryData(taskKeys.detail(1)).state).toBe('changes_requested')
    expect(state.qc.getQueryData(key).pages[0].items[0].state).toBe('changes_requested')
  })
})

const stateEvent = () => ({ id: 1, event: 'updated', source: 'write', updated_at: detail().updated_at, changed_fields: ['state', 'date_last_stage_update'] })
it.each([
  { order: 'refusal first', failedRead: false }, { order: 'transition first', failedRead: false },
  { order: 'refusal first', failedRead: true }, { order: 'transition first', failedRead: true },
])('rolls back a rejected name while retaining confirmed state ($order, failed read=$failedRead)', async ({ order, failedRead }) => {
  seed(); state.qc.setQueryData(taskKeys.detail(1), detail({ state: 'in_progress', updated_at: '2026-12-26T00:00:00.000000Z' }))
  if (failedRead) {
    const options = { staleTime: Infinity, retry: false, queryFn: async () => { throw new Error('offline') } }
    stops.push(new QueryObserver(state.qc, { ...options, queryKey: key }).subscribe(() => {}))
    stops.push(new QueryObserver(state.qc, { ...options, queryKey: taskKeys.detail(1) }).subscribe(() => {}))
  }
  useUpdateTask(); const update = state.mutation, input = { id: 1, patch: { name: 'Rejected' } }, edit = await update.onMutate(input)
  const m = transition(), ctx = await begin(m)
  const refuse = () => { const error = new Error('refused'); update.onError(error, input, edit); update.onSettled(undefined, error, input, edit) }
  if (order === 'refusal first') refuse()
  await succeed(m, ctx)
  if (order === 'transition first') refuse()
  expect(state.qc.getQueryData(key).pages[0].items[0]).toMatchObject({ name: 'Task', state: 'changes_requested' })
  expect(state.qc.getQueryData(taskKeys.detail(1))).toMatchObject({ name: 'Task', state: 'changes_requested' })
})
it('keeps an accepted overlapping priority when another layer is refused without active readers', async () => {
  seed(); state.qc.setQueryData(taskKeys.detail(1), detail({ state: 'in_progress', updated_at: '2026-12-26T00:00:00.000000Z' }))
  useUpdateTask(); const update = state.mutation
  const name = { id: 1, patch: { name: 'Rejected' } }, priority = { id: 1, patch: { priority: '2' } }
  const rejected = await update.onMutate(name), accepted = await update.onMutate(priority)
  const m = transition(), ctx = await begin(m)
  await succeed(m, ctx)
  const response = detail({ priority: '2', state: 'in_progress' })
  update.onSuccess(response, priority, accepted); update.onSettled(response, null, priority, accepted)
  const error = new Error('refused')
  update.onError(error, name, rejected); update.onSettled(undefined, error, name, rejected)
  expect(state.qc.getQueryData(key).pages[0].items[0]).toMatchObject({ name: 'Task', priority: '2', state: 'changes_requested' })
  expect(state.qc.getQueryData(taskKeys.detail(1))).toMatchObject({ name: 'Task', priority: '2', state: 'changes_requested' })
})
it('retains a newer remote name and state when an overlapping local edit is refused', async () => {
  seed(); state.qc.setQueryData(taskKeys.detail(1), detail({ state: 'in_progress' }))
  useUpdateTask(); const update = state.mutation, input = { id: 1, patch: { name: 'Rejected' } }, edit = await update.onMutate(input)
  const m = transition(), ctx = await begin(m)
  const remote = detail({ name: 'Remote', state: 'approved', updated_at: '2026-12-28T00:00:00.000001Z' })
  state.qc.setQueryData(taskKeys.detail(1), remote)
  state.qc.setQueryData(key, { pages: [{ items: [{ ...row, name: 'Remote', state: 'approved' }], total: 1 }], pageParams: [0] })
  await succeed(m, ctx)
  const error = new Error('refused'); update.onError(error, input, edit); update.onSettled(undefined, error, input, edit)
  expect(state.qc.getQueryData(taskKeys.detail(1))).toEqual(remote)
  expect(state.qc.getQueryData(key).pages[0].items[0]).toMatchObject({ name: 'Remote', state: 'approved' })
})
it('publishes accepted content fields that have no optimistic list representation', async () => {
  seed(); state.qc.setQueryData(taskKeys.detail(1), detail({ state: 'in_progress' }))
  useUpdateTask(); const update = state.mutation, input = { id: 1, patch: { description: 'Accepted content' } }, edit = await update.onMutate(input)
  const m = transition(), ctx = await begin(m)
  await succeed(m, ctx)
  const response = detail({ description_excerpt: 'Accepted content', description_html: '<p>Accepted content</p>' })
  update.onSuccess(response, input, edit); update.onSettled(response, null, input, edit)
  expect(state.qc.getQueryData(key).pages[0].items[0].description_excerpt).toBe('Accepted content')
  expect(state.qc.getQueryData(taskKeys.detail(1)).description_html).toBe('<p>Accepted content</p>')
})
it('settles the transition immediately while its summary and precise acknowledgement finish in the background', async () => {
  seed(); const summary = taskKeys.summary({ closed: false })
  state.qc.setQueryData(summary, { total: 50, open: 50, overdue: 0, done: 0 })
  let release!: (value: unknown) => void
  stops.push(new QueryObserver(state.qc, { queryKey: summary, staleTime: Infinity,
    queryFn: () => new Promise(resolve => { release = resolve }) }).subscribe(() => {}))
  const m = transition(), ctx = await begin(m)
  expect(m.onSuccess(detail(), variables, ctx)).toBeUndefined()
  m.onSettled(detail(), null, variables, ctx)
  let reconciled = false
  const event = reconcileTaskWriteEvent(state.qc, stateEvent()).then(value => { reconciled = true; return value })
  await Promise.resolve(); expect(reconciled).toBe(false)
  release({ total: 50, open: 50, overdue: 0, done: 0 })
  await expect(event).resolves.toBe(true)
})
it.each([
  { first: 'accepted', second: 'accepted', expected: 'C' },
  { first: 'accepted', second: 'refused', expected: 'B' },
  { first: 'late refusal', second: 'accepted', expected: 'C' },
])('composes consecutive conflicted name edits while a summary is pending ($first / $second)', async ({ first, second, expected }) => {
  seed(); state.qc.setQueryData(taskKeys.detail(1), detail({ state: 'in_progress', updated_at: '2026-12-26T00:00:00.000000Z' }))
  const summary = taskKeys.summary({ closed: false })
  state.qc.setQueryData(summary, { total: 50, open: 50, overdue: 0, done: 0 })
  let release!: (value: unknown) => void
  const pending = new Promise(resolve => { release = resolve })
  stops.push(new QueryObserver(state.qc, { queryKey: summary, staleTime: Infinity, queryFn: () => pending }).subscribe(() => {}))
  useUpdateTask(); const update = state.mutation, b = { id: 1, patch: { name: 'B' } }, c = { id: 1, patch: { name: 'C' } }
  const bctx = await update.onMutate(b)
  const m = transition(), ctx = await begin(m); await succeed(m, ctx)
  const finish = (input: any, context: any, accepted: boolean) => {
    if (accepted) {
      const response = detail({ name: input.patch.name })
      update.onSuccess(response, input, context); update.onSettled(response, null, input, context)
    } else {
      const error = new Error('refused'); update.onError(error, input, context); update.onSettled(undefined, error, input, context)
    }
  }
  try {
    if (first === 'accepted') finish(b, bctx, true)
    const cctx = await update.onMutate(c)
    expect(state.qc.getQueryData(key).pages[0].items[0].name).toBe('C')
    finish(c, cctx, second === 'accepted')
    if (first === 'late refusal') finish(b, bctx, false)
    expect(state.qc.getQueryData(key).pages[0].items[0]).toMatchObject({ name: expected, state: 'changes_requested' })
    expect(state.qc.getQueryData(taskKeys.detail(1))).toMatchObject({ name: expected, state: 'changes_requested' })
  } finally { release({ total: 50, open: 50, overdue: 0, done: 0 }) }
})
it.each(['before', 'after'])('acknowledges only the reconciled exact state write event arriving %s the response', async when => {
  seed(undefined, row, 3)
  const m = transition(), ctx = await begin(m)
  let result: Promise<boolean> | undefined
  if (when === 'before') result = reconcileTaskWriteEvent(state.qc, stateEvent())
  await succeed(m, ctx)
  await expect(result ?? reconcileTaskWriteEvent(state.qc, stateEvent())).resolves.toBe(true)
  await expect(reconcileTaskWriteEvent(state.qc, stateEvent())).resolves.toBe(false)
})
it('composes accepted fields without importing unrelated stale fields from another PATCH response', async () => {
  seed(); state.qc.setQueryData(taskKeys.detail(1), detail({ state: 'in_progress' }))
  const summary = taskKeys.summary({ closed: false })
  state.qc.setQueryData(summary, { total: 50, open: 50, overdue: 0, done: 0 })
  let release!: (value: unknown) => void
  const pending = new Promise(resolve => { release = resolve })
  stops.push(new QueryObserver(state.qc, { queryKey: summary, staleTime: Infinity, queryFn: () => pending }).subscribe(() => {}))
  useUpdateTask(); const update = state.mutation, priority = { id: 1, patch: { priority: '2' } }
  const accepted = await update.onMutate(priority)
  const m = transition(), ctx = await begin(m); await succeed(m, ctx)
  try {
    const result = detail({ priority: '2' })
    update.onSuccess(result, priority, accepted); update.onSettled(result, null, priority, accepted)
    const name = { id: 1, patch: { name: 'B' } }, named = await update.onMutate(name)
    const stale = detail({ name: 'B', priority: '0' })
    update.onSuccess(stale, name, named); update.onSettled(stale, null, name, named)
    const next = { id: 1, patch: { priority: '3' } }, rejected = await update.onMutate(next)
    expect(state.qc.getQueryData(key).pages[0].items[0].priority).toBe('3')
    const error = new Error('refused'); update.onError(error, next, rejected); update.onSettled(undefined, error, next, rejected)
    expect(state.qc.getQueryData(key).pages[0].items[0]).toMatchObject({ name: 'B', priority: '2', state: 'changes_requested' })
    expect(state.qc.getQueryData(taskKeys.detail(1))).toMatchObject({ name: 'B', priority: '2', state: 'changes_requested' })
  } finally { release({ total: 50, open: 50, overdue: 0, done: 0 }) }
})
it.each([
  { changed_fields: ['state', 'name'] }, { changed_fields: ['state', 'project_id'] },
  { changed_fields: ['date_last_stage_update'] }, { source: undefined },
  { updated_at: '2026-12-27T00:00:00.000002Z' },
])('keeps mixed, remote and unknown events conservative %j', async change => {
  seed(); const m = transition(), ctx = await begin(m); await succeed(m, ctx)
  await expect(reconcileTaskWriteEvent(state.qc, { ...stateEvent(), ...change })).resolves.toBe(false)
})
it('cannot register a transition acknowledgement across socket generation cleanup', async () => {
  seed(); const m = transition(), ctx = await begin(m)
  clearTaskWriteAcknowledgements(state.qc)
  await succeed(m, ctx)
  await expect(reconcileTaskWriteEvent(state.qc, stateEvent())).resolves.toBe(false)
})
it.each(['before', 'after'])('does not replay three pages for the real own bus event %s the response', async when => {
  seed(undefined, row, 3)
  let socket: any
  vi.stubGlobal('useRuntimeConfig', () => ({ public: { wsUrl: '' } }))
  vi.stubGlobal('location', { protocol: 'https:', host: 'test' })
  vi.stubGlobal('$fetch', vi.fn(async () => ({ result: { websocket_worker_version: '19.0-2' } })))
  vi.stubGlobal('WebSocket', class { constructor() { socket = this }; send() {}; close() {} })
  setBusQueryClient(state.qc); await useBus().connect(); socket.onopen?.()
  const reads = vi.fn(async () => ({ items: [row], total: 150 }))
  stops.push(new InfiniteQueryObserver(state.qc, { queryKey: key, staleTime: Infinity, initialPageParam: 0, queryFn: reads, getNextPageParam: () => undefined }).subscribe(() => {}))
  const send = () => socket.onmessage({ data: JSON.stringify([{ id: 1, message: { type: 'liwan/task', payload: stateEvent() } }]) })
  try {
    const m = transition(), ctx = await begin(m)
    if (when === 'before') send()
    await succeed(m, ctx)
    if (when === 'after') send()
    await new Promise(resolve => setTimeout(resolve, 20))
    expect(reads).not.toHaveBeenCalled()
    expect(state.qc.getQueryData(key).pages[0].items[0].state).toBe('changes_requested')
  } finally { useBus().disconnect() }
})

it('cannot acknowledge a transition whose required summary reconciliation failed', async () => {
  seed()
  const summaryKey = taskKeys.summary({ closed: false })
  state.qc.setQueryData(summaryKey, { total: 50, open: 50, overdue: 0, done: 0 })
  stops.push(new QueryObserver(state.qc, { queryKey: summaryKey, staleTime: Infinity, retry: false,
    queryFn: async () => { throw new Error('offline') } }).subscribe(() => {}))
  const m = transition(), ctx = await begin(m)
  await succeed(m, ctx)
  await expect(reconcileTaskWriteEvent(state.qc, stateEvent())).resolves.toBe(false)
})
it.each([
  { before: row, state: 'done', result: detail({ state: 'done', is_closed: true }) },
  { before: { ...row, state: 'done', is_closed: true }, state: 'in_progress', result: detail({ state: 'in_progress' }) },

])('rereads real closed-boundary transition to $state', async ({ before, state: requestedState, result }) => {
  const queryKey = seed({ closed: before.is_closed }, before as Task)
  const m = transition(), input = { id: 1, state: requestedState as TaskState }, ctx = await begin(m, input)
  await succeed(m, ctx, result, input)
  expect(state.qc.getQueryState(queryKey).isInvalidated).toBe(true)
})
