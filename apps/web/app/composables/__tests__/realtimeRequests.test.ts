import { afterEach, expect, it, vi } from 'vitest'
import { QueryClient, QueryObserver } from '@tanstack/vue-query'
import { setBusQueryClient, useBus, chatTypists } from '../useBus'
import { BUS_COLLECTION_REFETCH_MS, BUS_RECORD_REFETCH_MS } from '../busRefetchThrottle'
import { scheduleKeys } from '../useProjectSchedule'
import { governanceKeys } from '../projectGovernanceKeys'
import { baselineKeys } from '../projectBaselineKeys'
import { changeKeys } from '../projectChangeKeys'
import { projectKeys } from '../projectKeys'
import { projectsAtRiskAttention } from '../../modules/pmo/attention'
import { inboxKeys } from '../inbox/useInbox'
import { inboxOrderKeys } from '../inbox/useInboxOrders'
import { inboxFlowKeys } from '../inbox/useInboxFlows'
import { inboxCampaignKeys } from '../inbox/useInboxCampaigns'
import { inboxReportKeys } from '../inbox/useInboxReports'
import { inboxCatalogKeys } from '../inbox/useInboxCatalog'
import { inboxSettingsKeys } from '../inbox/useInboxSettings'
import { inboxAutomationKeys } from '../inbox/useInboxAutomation'
import { inboxHealthKeys } from '../inbox/useInboxChannelHealth'
import { inboxTikTokKeys } from '../inbox/inboxTikTok'
import { DEFAULT_INBOX_LIST_ROUTE } from '../inbox/inboxListRoute'
import { DEFAULT_CAMPAIGN_LIST_ROUTE, DEFAULT_RECIPIENT_ROUTE, DEFAULT_AUDIENCE_LIST_ROUTE, DEFAULT_MEMBER_ROUTE } from '../../utils/inboxCampaignRoute'
import { InboxOrderSchema, type InboxOrderPaymentStatus } from '@liwan/contracts'
vi.mock('@/modules/registry', () => ({ hasFeature: () => true }))

let socket: { onopen?: () => void; onmessage?: (e: { data: string }) => void }
const clients: QueryClient[] = []
afterEach(() => { useBus().disconnect(); clients.forEach(c => c.clear()); vi.useRealTimers(); vi.unstubAllGlobals() })
async function setup(keys: readonly (readonly unknown[])[], firstRead?: () => Promise<object>) {
  vi.stubGlobal('useRuntimeConfig', () => ({ public: { wsUrl: '' } }))
  vi.stubGlobal('location', { protocol: 'https:', host: 'liwan.test' })
  vi.stubGlobal('$fetch', vi.fn(async () => ({ result: { websocket_worker_version: '19.0-2' } })))
  vi.stubGlobal('WebSocket', class { onopen?: () => void; onmessage?: (event: { data: string }) => void; constructor() { socket = this }; send() {}; close() {} })
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  clients.push(qc)
  const starts = keys.map(() => vi.fn(async () => ({})))
  if (firstRead) starts[0]!.mockImplementationOnce(firstRead)
  const observers = keys.map((queryKey, index) => new QueryObserver(qc, { queryKey, queryFn: starts[index] }))
  const stops = observers.map(o => o.subscribe(() => {}))
  await vi.waitFor(() => expect(starts.every(fn => fn.mock.calls.length === 1)).toBe(true))
  starts.forEach(fn => fn.mockClear())
  setBusQueryClient(qc)
  await useBus().connect()
  socket.onopen?.()
  return { qc, starts, stops, send: (type: string, payload: object) => socket.onmessage?.({ data: JSON.stringify([{ id: 1, message: { type, payload } }]) }) }
}
it('updates typing without starting any durable chat query', async () => {
  const { starts, send, stops } = await setup([['chat', 7, 'list'], ['chat', 7, 'detail', 3], ['chat', 7, 'messages', 3, {}]])
  send('liwan/chat', { id: 3, event: 'typing', user_id: 8, is_typing: true })
  expect(chatTypists.value).toHaveLength(1)
  await Promise.resolve()
  expect(starts.map(fn => fn.mock.calls.length)).toEqual([0, 0, 0])
  send('liwan/chat', { id: 3, event: 'typing', user_id: 8, is_typing: false })
  expect(chatTypists.value).toEqual([])
  stops.forEach(stop => stop())
})
it('refreshes only the affected chat thread and lists', async () => {
  const { starts, send, stops } = await setup([['chat', 7, 'list'], ['chat', 7, 'messages', 3, {}], ['chat', 7, 'messages', 4, {}], ['chat', 7, 'recipients', '', 0]])
  send('liwan/chat', { id: 3, event: 'message_created' })
  await vi.waitFor(() => expect(starts.map(fn => fn.mock.calls.length)).toEqual([1, 1, 0, 0]))
  stops.forEach(stop => stop())
})
it('keeps an unrelated inbox history and settings untouched', async () => {
  const { starts, send, stops } = await setup([['inbox', 'conversations'], ['inbox', 'messages', 3], ['inbox', 'messages', 4], ['inbox', 'canned-replies'], ['inbox', 'templates', 9]])
  send('liwan/inbox', { ids: [3], event: 'conversation' })
  await vi.waitFor(() => expect(starts.map(fn => fn.mock.calls.length)).toEqual([1, 1, 0, 0, 0]))
  stops.forEach(stop => stop())
})
it('still accepts a legacy single-id conversation event', async () => {
  const { starts, send, stops } = await setup([['inbox', 'messages', 3]])
  send('liwan/inbox', { id: 3, event: 'conversation' })
  await vi.waitFor(() => expect(starts[0]!.mock.calls.length).toBe(1))
  stops.forEach(stop => stop())
})
it('template events refresh templates without replaying message history', async () => {
  const { starts, send, stops } = await setup([['inbox', 'messages', 3], ['inbox', 'templates', 9], ['inbox', 'template', 2]])
  send('liwan/inbox', { id: 2, event: 'template' })
  await vi.waitFor(() => expect(starts.map(fn => fn.mock.calls.length)).toEqual([0, 1, 1]))
  stops.forEach(stop => stop())
})
it('retains hidden-tab staleness and reconciles on return without background query starts', async () => {
  const listeners = new Map<string, () => void>()
  const document = { visibilityState: 'hidden', addEventListener: (name: string, fn: () => void) => listeners.set(name, fn), removeEventListener: (name: string) => listeners.delete(name) }
  vi.stubGlobal('document', document)
  const { starts, send, stops } = await setup([['chat', 7, 'messages', 3, {}], ['inbox', 'messages', 3]])
  send('liwan/chat', { id: 3, event: 'message_created' }); send('liwan/inbox', { ids: [3], event: 'conversation' })
  await new Promise(resolve => setTimeout(resolve, 10))
  expect(starts.map(fn => fn.mock.calls.length)).toEqual([0, 0])
  document.visibilityState = 'visible'; listeners.get('visibilitychange')!()
  await vi.waitFor(() => expect(starts.map(fn => fn.mock.calls.length)).toEqual([1, 1]))
  stops.forEach(stop => stop())
})
it.each(['initial', 'refetch'] as const)('retains a hidden event across a pending %s snapshot until one visible catchup', async phase => {
  const listeners = new Map<string, () => void>()
  const document = { visibilityState: 'visible', addEventListener: (name: string, fn: () => void) => listeners.set(name, fn), removeEventListener: (name: string) => listeners.delete(name) }
  vi.stubGlobal('document', document)
  let release!: (value: object) => void
  const snapshot = new Promise<object>(resolve => { release = resolve })
  const key = ['inbox', 'messages', 3]
  const { qc, starts, send, stops } = await setup([key, ['inbox', 'messages', 4]], phase === 'initial' ? () => snapshot : undefined)
  starts[0]!.mockResolvedValue({ version: 'post-event' })
  const before = phase === 'initial' ? 0 : 1
  try {
    if (phase === 'refetch') {
      starts[0]!.mockImplementationOnce(() => snapshot)
      void qc.refetchQueries({ queryKey: key, exact: true })
      await vi.waitFor(() => expect(starts[0]).toHaveBeenCalledTimes(1))
    }
    document.visibilityState = 'hidden'
    send('liwan/inbox', { ids: [3], event: 'conversation' })
    await Promise.resolve()
    release({ version: 'pre-event' })
    await vi.waitFor(() => expect(qc.getQueryState(key)?.fetchStatus).toBe('idle'))
    expect(qc.getQueryData(key)).toEqual({ version: 'pre-event' })
    expect(starts.map(fn => fn.mock.calls.length)).toEqual([before, 0])
    document.visibilityState = 'visible'; listeners.get('visibilitychange')!()
    await vi.waitFor(() => expect(qc.getQueryData(key)).toEqual({ version: 'post-event' }))
    expect(starts.map(fn => fn.mock.calls.length)).toEqual([before + 1, 0])
  } finally { stops.forEach(stop => stop()) }
})
it('retains a hidden event while a visible event catchup is still fetching', async () => {
  const listeners = new Map<string, () => void>()
  const document = { visibilityState: 'visible', addEventListener: (name: string, fn: () => void) => listeners.set(name, fn), removeEventListener: (name: string) => listeners.delete(name) }
  vi.stubGlobal('document', document)
  const key = ['inbox', 'messages', 3]
  const { qc, starts, send, stops } = await setup([key, ['inbox', 'messages', 4]])
  let releaseRead!: (value: object) => void
  let releaseCatchup!: (value: object) => void
  starts[0]!.mockImplementationOnce(() => new Promise(resolve => { releaseRead = resolve }))
  starts[0]!.mockImplementationOnce(() => new Promise(resolve => { releaseCatchup = resolve }))
  starts[0]!.mockResolvedValue({ version: 'latest' })
  try {
    void qc.refetchQueries({ queryKey: key, exact: true })
    await vi.waitFor(() => expect(starts[0]).toHaveBeenCalledTimes(1))
    send('liwan/inbox', { ids: [3], event: 'conversation' })
    await Promise.resolve()
    releaseRead({ version: 'old' })
    await vi.waitFor(() => expect(starts[0]).toHaveBeenCalledTimes(2))
    document.visibilityState = 'hidden'
    send('liwan/inbox', { ids: [3], event: 'conversation' })
    await Promise.resolve()
    releaseCatchup({ version: 'before-hidden-event' })
    await vi.waitFor(() => expect(qc.getQueryState(key)?.fetchStatus).toBe('idle'))
    expect(qc.getQueryData(key)).toEqual({ version: 'before-hidden-event' })
    expect(starts.map(fn => fn.mock.calls.length)).toEqual([2, 0])
    document.visibilityState = 'visible'; listeners.get('visibilitychange')!()
    await vi.waitFor(() => expect(qc.getQueryData(key)).toEqual({ version: 'latest' }))
    expect(starts.map(fn => fn.mock.calls.length)).toEqual([3, 0])
  } finally { stops.forEach(stop => stop()) }
})
it('coalesces a burst during a slow read and reconciles once, one interval after that read started', async () => {
  vi.useFakeTimers()
  const { starts, send, stops } = await setup([['inbox', 'messages', 3]])
  let release!: (value: object) => void
  starts[0]!.mockImplementationOnce(() => new Promise(resolve => { release = resolve }))
  send('liwan/inbox', { ids: [3], event: 'conversation' })
  await vi.advanceTimersByTimeAsync(0)
  expect(starts[0]).toHaveBeenCalledTimes(1)
  for (let i = 0; i < 100; i++) send('liwan/inbox', { ids: [3], event: 'conversation' })
  await vi.advanceTimersByTimeAsync(10)
  expect(starts[0]).toHaveBeenCalledTimes(1)
  release({})
  await vi.advanceTimersByTimeAsync(BUS_RECORD_REFETCH_MS - 11)
  expect(starts[0]).toHaveBeenCalledTimes(1)
  await vi.advanceTimersByTimeAsync(1)
  expect(starts[0]).toHaveBeenCalledTimes(2)
  await vi.advanceTimersByTimeAsync(BUS_COLLECTION_REFETCH_MS)
  expect(starts[0]).toHaveBeenCalledTimes(2)
  stops.forEach(stop => stop())
})
it('task events refresh project aggregates without unrelated followers, settings or updates', async () => {
  const { starts, send, stops } = await setup([['tasks', 'detail', 1], ['projects', 'detail', 5], ['projects', 'detail', 5, 'stages'], ['projects', 'detail', 5, 'followers'], ['projects', 'detail', 5, 'updates'], ['projects', 'settings'], ['projects', 'summary', {}], ['projects', 'detail', 8]])
  clients.at(-1)!.setQueryData(['tasks', 'detail', 1], { id: 1, project: { id: 5 } })
  send('liwan/task', { id: 1, event: 'updated', source: 'write', changed_fields: ['priority'] })
  await vi.waitFor(() => expect(starts.map(fn => fn.mock.calls.length)).toEqual([1, 1, 1, 0, 0, 0, 1, 0]))
  stops.forEach(stop => stop())
})

// Count cache work as well as requests: a large frame must not rescan every
// cached task page once for each id, even when most details are unopened.
it.each([false, true])('bounds a task burst to one cache traversal (uncached task=%s)', async unknown => {
  vi.useFakeTimers()
  const { qc } = await setup([])
  let pageReads = 0
  let rowReads = 0
  for (let list = 0; list < 2; list++) {
    const pages = Array.from({ length: 3 }, (_, page) => {
      const items = Array.from({ length: 50 }, (_, row) => ({
        get id() { rowReads++; return list * 150 + page * 50 + row + 1 },
        project: { id: 5 },
      }))
      return { get items() { pageReads++; return items } }
    })
    qc.setQueryData(['tasks', 'list', { list }], { pages, pageParams: [0, 50, 100] })
  }
  qc.setQueryData(['tasks', 'list', { duplicate: true }], { pages: [{ items: [{ id: 241, project: { id: 99 } }, { id: 243, project: { id: 99 } }] }], pageParams: [0] })
  qc.setQueryData(['tasks', 'detail', 242], { id: 242, project: { id: 8 } })
  qc.setQueryData(['tasks', 'detail', 243], { id: 243, project: null })
  const protectedKeys = [projectKeys.followers(5), projectKeys.updates(5), ['projects', 'settings']]
  const projectIds = [5, 8, 99]
  for (const id of projectIds) qc.setQueryData(projectKeys.detail(id), { id })
  protectedKeys.forEach(key => qc.setQueryData(key, {}))
  pageReads = rowReads = 0
  const listReads = vi.spyOn(qc, 'getQueriesData')
  const scans = vi.spyOn(qc.getQueryCache(), 'findAll')
  const ids = [...Array.from({ length: 20 }, (_, index) => 241 + index), 241, ...(unknown ? [999] : [])]
  const frame = ids.map((id, index) => ({ id: index + 1, message: { type: 'liwan/task', payload: { id, event: 'updated', source: 'write', changed_fields: ['priority'] } } }))
  try {
    socket.onmessage?.({ data: JSON.stringify(frame) })
    await vi.advanceTimersByTimeAsync(0)
    const cost = { listReads: listReads.mock.calls.length, scans: scans.mock.calls.length, pageReads, rowReads }
    expect(cost).toEqual({ listReads: 1, scans: 5, pageReads: 6, rowReads: unknown ? 300 : 260 })
    expect(projectIds.map(id => qc.getQueryState(projectKeys.detail(id))?.isInvalidated)).toEqual([true, true, unknown])
    expect(protectedKeys.map(key => qc.getQueryState(key)?.isInvalidated)).toEqual([false, false, false])
  } finally { listReads.mockRestore(); scans.mockRestore() }
})

it.each([
  { reason: 'first cached row, including an unassigned task', detail: undefined, rows: [{ id: 1, project: null }], ids: [1, 2], expected: [false, true, false] },
  { reason: 'unassigned detail before an old list association', detail: { id: 1, project: null }, rows: [{ id: 1, project: { id: 5 } }], ids: [1], expected: [false, false, false] },
  { reason: 'detail before an old list association', detail: { id: 1, project: { id: 8 } }, rows: [{ id: 1, project: { id: 5 } }], ids: [1], expected: [false, true, false] },
])('preserves project association priority: $reason', async ({ detail, rows, ids, expected }) => {
  vi.useFakeTimers()
  const { qc } = await setup([])
  qc.setQueryData(['tasks', 'list', { first: true }], { pages: [{ items: rows }], pageParams: [0] })
  qc.setQueryData(['tasks', 'list', { second: true }], { pages: [{ items: [{ id: 1, project: { id: 99 } }, { id: 2, project: { id: 8 } }] }], pageParams: [0] })
  if (detail) qc.setQueryData(['tasks', 'detail', 1], detail)
  const keys = [projectKeys.detail(5), projectKeys.detail(8), projectKeys.detail(99)]
  keys.forEach(key => qc.setQueryData(key, {}))
  socket.onmessage?.({ data: JSON.stringify(ids.map((id, index) => ({ id: index, message: { type: 'liwan/task', payload: { id, source: 'write', changed_fields: ['priority'] } } }))) })
  await vi.advanceTimersByTimeAsync(0)
  expect(keys.map(key => qc.getQueryState(key)?.isInvalidated)).toEqual(expected)
})

it.each(['unknown origin', 'mixed origins', 'project move'] as const)('skips association reads when a task burst already requires broad aggregates: %s', async reason => {
  vi.useFakeTimers()
  const { qc } = await setup([])
  const listKey = ['tasks', 'list', {}]
  qc.setQueryData(listKey, { pages: [{ items: [{ id: 1, project: { id: 5 } }] }], pageParams: [0] })
  const keys = [projectKeys.detail(5), projectKeys.detail(8), projectKeys.followers(8), projectKeys.updates(8)]
  keys.forEach(key => qc.setQueryData(key, {}))
  const details = vi.spyOn(qc, 'getQueryData')
  const lists = vi.spyOn(qc, 'getQueriesData')
  const payloads = [{ id: 1, event: 'updated', source: 'write', changed_fields: ['priority'] },
    { id: reason === 'mixed origins' ? 1 : 2, event: 'updated', ...(reason === 'project move' ? { source: 'write', changed_fields: ['project_id'] } : {}) }]
  try {
    socket.onmessage?.({ data: JSON.stringify(payloads.map((payload, id) => ({ id, message: { type: 'liwan/task', payload } }))) })
    await vi.advanceTimersByTimeAsync(0)
    expect({ details: details.mock.calls.length, lists: lists.mock.calls.length }).toEqual({ details: 0, lists: 0 })
    expect(keys.map(key => qc.getQueryState(key)?.isInvalidated)).toEqual([true, true, false, false])
  } finally { details.mockRestore(); lists.mockRestore() }
})

it('does not apply a queued task burst to a replacement session client', async () => {
  vi.useFakeTimers()
  const { qc } = await setup([])
  const key = projectKeys.detail(5)
  qc.setQueryData(key, {})
  socket.onmessage?.({ data: JSON.stringify([{ id: 1, message: { type: 'liwan/task', payload: { id: 1 } } }]) })
  // The frame starts reconciliation, then its continuations lose ownership.
  await Promise.resolve()
  const replacement = new QueryClient()
  clients.push(replacement)
  replacement.setQueryData(key, {})
  setBusQueryClient(replacement)
  await vi.advanceTimersByTimeAsync(0)
  expect(qc.getQueryState(key)?.isInvalidated).toBe(false)
  expect(replacement.getQueryState(key)?.isInvalidated).toBe(false)
})

it.each([true, false])('task events refresh live EVM and variance without baseline snapshots (known project=%s)', async known => {
  const keys = [
    ['projects', 'detail', 5, 'evm'], ['projects', 'detail', 5, 'baselines', 'variance'],
    ['projects', 'detail', 5, 'baselines', 'list', {}], ['projects', 'detail', 5, 'baselines', 'item', 1],
    ['projects', 'detail', 5, 'followers'], ['projects', 'detail', 5, 'updates'], ['projects', 'settings'],
    ['projects', 'detail', 8, 'evm'], ['projects', 'detail', 8, 'baselines', 'variance'],
  ]
  const { qc, starts, send, stops } = await setup(keys)
  if (known) qc.setQueryData(['tasks', 'detail', 1], { id: 1, project: { id: 5 } })
  try {
    send('liwan/task', { id: 1, event: 'updated', source: 'write', changed_fields: ['priority'] })
    await vi.waitFor(() => expect(starts.map(fn => fn.mock.calls.length)).toEqual([1, 1, 0, 0, 0, 0, 0, known ? 0 : 1, known ? 0 : 1]))
  } finally { stops.forEach(stop => stop()) }
})

it.each([true, false])('task events refresh schedule and live governance tasks only (known project=%s)', async known => {
  const keys = [
    scheduleKeys.detail(5), [...governanceKeys.all(5), 'task-page', { closed: false, offset: 0 }],
    governanceKeys.raci(5), governanceKeys.register(5, {}), governanceKeys.registerItem(5, 1),
    governanceKeys.stakeholders(5, {}), governanceKeys.stakeholder(5, 1), changeKeys.list(5, {}),
    baselineKeys.list(5, {}), baselineKeys.item(5, 1), projectKeys.followers(5), projectKeys.updates(5), projectKeys.minimal,
    scheduleKeys.detail(8), [...governanceKeys.all(8), 'task-page', { closed: false, offset: 0 }],
  ]
  const { qc, starts, send, stops } = await setup(keys)
  if (known) qc.setQueryData(['tasks', 'detail', 1], { id: 1, project: { id: 5 } })
  try {
    send('liwan/task', { id: 1, event: 'updated', source: 'write', changed_fields: ['priority'] })
    await vi.waitFor(() => expect(starts.map(read => read.mock.calls.length)).toEqual([1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, known ? 0 : 1, known ? 0 : 1]))
  } finally { stops.forEach(stop => stop()) }
})

it('a task event refreshes canonical analytics and the project-status attention reader', async () => {
  const keys = [projectKeys.analytics({ q: 'Company', status: 'at_risk' }), projectsAtRiskAttention.queryKey, projectKeys.minimal]
  const { qc, starts, send, stops } = await setup(keys)
  qc.setQueryData(['tasks', 'detail', 1], { id: 1, project: { id: 5 } })
  try {
    send('liwan/task', { id: 1, event: 'updated', source: 'write', changed_fields: ['priority'] })
    await vi.waitFor(() => expect(starts.map(read => read.mock.calls.length)).toEqual([1, 1, 0]))
  } finally { stops.forEach(stop => stop()) }
})

it.each([
  { reason: 'project move', metadata: { source: 'write', changed_fields: ['project_id'] } },
  { reason: 'parent move', metadata: { source: 'write', changed_fields: ['parent_id'] } },
  { reason: 'mixed or unknown origin', metadata: {} },
  { reason: 'missing changed fields', metadata: { source: 'write' } },
])('refreshes old and possible new project task views after a $reason', async ({ metadata }) => {
  const keys = [scheduleKeys.detail(5), scheduleKeys.detail(8),
    [...governanceKeys.all(5), 'task-page', { closed: false, offset: 0 }],
    [...governanceKeys.all(8), 'task-page', { closed: false, offset: 0 }],
    projectKeys.followers(5), projectKeys.followers(8), projectKeys.updates(8), governanceKeys.stakeholders(8, {}), baselineKeys.item(8, 1)]
  const { qc, starts, send, stops } = await setup(keys)
  qc.setQueryData(['tasks', 'detail', 1], { id: 1, project: { id: 5 } })
  try {
    send('liwan/task', { id: 1, event: 'updated', ...metadata })
    await vi.waitFor(() => expect(starts.map(read => read.mock.calls.length)).toEqual([1, 1, 1, 1, 0, 0, 0, 0, 0]))
  } finally { stops.forEach(stop => stop()) }
})

function inboxOrder(status: InboxOrderPaymentStatus, id = 80, conversationId = 3) {
  return InboxOrderSchema.parse({
    id, conversation_id: conversationId, channel: { id: 5, name: 'WhatsApp' }, contact: { id: 7, name: 'Customer', erased: false },
    message_id: null, state: 'ordered', reference: `SO${id}`, lines: [], cart_total: null, cart_currency: null,
    total: 100, currency: 'SAR', price_changed: false,
    payment: { status, amount_total: 100, amount_due: status === 'paid' ? 0 : 100, refund_due: false, needs_attention: false, currency: 'SAR', expires_at: '2026-11-07T00:00:00Z' },
    pay_link_sent_at: '2026-11-06T10:00:00Z', created_by: { id: 1, name: 'Agent' }, created_at: '2026-11-06T10:00:00Z',
  })
}
it.each(['paid', 'cancelled'] as const)('a payment %s event updates order cards, membership and history using the canonical relation', async status => {
  const keys = [inboxOrderKeys.list({ payment_status: 'payable' }), inboxOrderKeys.list({ payment_status: status }),
    inboxOrderKeys.ofConversation(3), inboxOrderKeys.ofConversation(4), inboxOrderKeys.detail(80), inboxOrderKeys.detail(3), inboxOrderKeys.detail(82),
    inboxKeys.messagesOf(3), inboxKeys.messagesOf(4)]
  const { qc, starts, send, stops } = await setup(keys)
  const before = inboxOrder('payable'), current = inboxOrder(status)
  const pending = { items: [before], total: 1 }, empty = { items: [], total: 0 }, changed = { items: [current], total: 1 }
  const old = [pending, empty, pending, { items: [inboxOrder('payable', 81, 4)], total: 1 }, before, inboxOrder('payable', 3, 4), {}, { items: [], total: 0 }, { items: [], total: 0 }]
  const next = [empty, changed, changed, old[3], current, old[5], current, { items: [{ id: 90, body: status }], total: 1 }, old[8]]
  keys.forEach((key, index) => { qc.setQueryData(key, old[index]); starts[index]!.mockResolvedValue(next[index]!) })
  const inactiveKey = inboxOrderKeys.detail(83)
  qc.setQueryData(inactiveKey, inboxOrder('payable', 83))
  try {
    send('liwan/inbox', { ids: [3], event: 'conversation' })
    await vi.waitFor(() => {
      expect(qc.getQueryData(keys[0]!)).toEqual(empty)
      expect(qc.getQueryData(keys[1]!)).toEqual(changed)
      expect(qc.getQueryData(keys[2]!)).toEqual(changed)
      expect(qc.getQueryData(keys[4]!)).toEqual(current)
      expect(qc.getQueryData(keys[6]!)).toEqual(current)
    })
    expect(starts.map(read => read.mock.calls.length)).toEqual([1, 1, 1, 0, 1, 0, 1, 1, 0])
    expect(qc.getQueryState(inactiveKey)?.isInvalidated).toBe(true)
    expect(qc.getQueryData(inactiveKey)).toEqual(inboxOrder('payable', 83))
  } finally { stops.forEach(stop => stop()) }
})

type InboxEventCase = { name: string; key: readonly unknown[]; conversation: number; template: number; data?: unknown }
const inboxEventCases: InboxEventCase[] = [
  { name: 'all conversation filters', key: inboxKeys.list({ ...DEFAULT_INBOX_LIST_ROUTE, state: 'closed', offset: 20 }), conversation: 1, template: 0 },
  { name: 'matching conversation', key: inboxKeys.detail(3), conversation: 1, template: 0 },
  { name: 'other conversation', key: inboxKeys.detail(4), conversation: 0, template: 0 },
  { name: 'matching history', key: inboxKeys.messagesOf(3), conversation: 1, template: 0 },
  { name: 'other history', key: inboxKeys.messagesOf(4), conversation: 0, template: 0 },
  { name: 'global empty order filter', key: inboxOrderKeys.list({ payment_status: 'paid', offset: 20 }), conversation: 1, template: 0 },
  { name: 'conversation orders', key: inboxOrderKeys.ofConversation(3), conversation: 1, template: 0 },
  { name: 'other conversation orders', key: inboxOrderKeys.ofConversation(4), conversation: 0, template: 0 },
  { name: 'known order relation', key: inboxOrderKeys.detail(80), data: { conversation_id: 3 }, conversation: 1, template: 0 },
  { name: 'different order relation even with matching numeric id', key: inboxOrderKeys.detail(3), data: { conversation_id: 4 }, conversation: 0, template: 0 },
  { name: 'unknown order relation', key: inboxOrderKeys.detail(82), conversation: 1, template: 0 },
  { name: 'flow list', key: inboxFlowKeys.list(5, { status: 'published' }), conversation: 1, template: 1 },
  { name: 'flow count', key: inboxFlowKeys.flow(20), conversation: 1, template: 1 },
  { name: 'global submission filter', key: inboxFlowKeys.submissions(20, { offset: 20 }), conversation: 1, template: 1 },
  { name: 'conversation submissions', key: inboxFlowKeys.conversation(3), conversation: 1, template: 0 },
  { name: 'other submissions', key: inboxFlowKeys.conversation(4), conversation: 0, template: 0 },
  { name: 'completed campaign list', key: inboxCampaignKeys.list({ ...DEFAULT_CAMPAIGN_LIST_ROUTE, state: 'done' }), conversation: 1, template: 1 },
  { name: 'campaign detail', key: inboxCampaignKeys.detail(10), conversation: 1, template: 1 },
  { name: 'filtered campaign recipients', key: inboxCampaignKeys.recipients(10, { ...DEFAULT_RECIPIENT_ROUTE, state: 'read' }), conversation: 1, template: 1 },
  { name: 'matching preview template', key: inboxCampaignKeys.preview({ template_id: 2, params: [] }), conversation: 0, template: 1 },
  { name: 'other preview template', key: inboxCampaignKeys.preview({ template_id: 9, params: [] }), conversation: 0, template: 0 },
  { name: 'unknown preview template', key: [...inboxCampaignKeys.campaigns, 'preview', {}], conversation: 0, template: 1 },
  { name: 'audience list', key: inboxCampaignKeys.audienceList(DEFAULT_AUDIENCE_LIST_ROUTE), conversation: 1, template: 1 },
  { name: 'audience choices', key: [...inboxCampaignKeys.audiences, 'choices'], conversation: 1, template: 1 },
  { name: 'audience count', key: inboxCampaignKeys.audience(7), conversation: 1, template: 1 },
  { name: 'filtered audience members', key: inboxCampaignKeys.members(7, { ...DEFAULT_MEMBER_ROUTE, consent: 'opted_in' }), conversation: 1, template: 1 },
  { name: 'contact consent', key: inboxCampaignKeys.marketing(7), conversation: 1, template: 1 },
  { name: 'channel metadata', key: inboxSettingsKeys.channels, conversation: 1, template: 1 },
  { name: 'exact channel metadata', key: inboxSettingsKeys.channel(5), conversation: 1, template: 1 },
  { name: 'account sending budget', key: inboxCampaignKeys.sending(5), conversation: 1, template: 1 },
  { name: 'channel alerts', key: inboxHealthKeys.alerts(5, 20), conversation: 1, template: 1 },
  { name: 'TikTok shortcut audit', key: inboxTikTokKeys.shortcuts(5), conversation: 1, template: 0 },
  { name: 'TikTok import status', key: inboxTikTokKeys.sync(5), conversation: 1, template: 0 },
  { name: 'report overview opportunistic preservation', key: inboxReportKeys.overview({}), conversation: 1, template: 1 },
  { name: 'report breakdown opportunistic preservation', key: inboxReportKeys.breakdown('channel', {}), conversation: 1, template: 1 },
  { name: 'cost report preservation', key: inboxReportKeys.costs({}), conversation: 1, template: 1 },
  { name: 'report channel refs preservation', key: ['inbox', 'reports', 'channels', '2026-11-07'], conversation: 1, template: 1 },
  { name: 'template analytics list', key: inboxReportKeys.templates({ channel_id: 5 }), conversation: 1, template: 1 },
  { name: 'matching template analytics detail', key: inboxReportKeys.template(2, {}), conversation: 1, template: 1 },
  { name: 'other template analytics detail', key: inboxReportKeys.template(9, {}), conversation: 1, template: 0 },
  { name: 'filtered templates', key: inboxKeys.templateList(5, { status: 'approved' }), conversation: 0, template: 1 },
  { name: 'another template filter', key: inboxKeys.templateList(5, { category: 'marketing' }), conversation: 0, template: 1 },
  { name: 'changed template definition', key: inboxKeys.template(2), conversation: 0, template: 1 },
  { name: 'other template definition', key: inboxKeys.template(9), conversation: 0, template: 0 },
  { name: 'canned replies', key: inboxKeys.canned, conversation: 0, template: 0 },
  { name: 'tags', key: inboxKeys.tags, conversation: 0, template: 0 },
  { name: 'agents', key: inboxKeys.agents, conversation: 0, template: 0 },
  { name: 'settings', key: inboxSettingsKeys.settings, conversation: 0, template: 0 },
  { name: 'departments', key: inboxSettingsKeys.departments, conversation: 0, template: 0 },
  { name: 'channel refs', key: inboxSettingsKeys.channelRef(5), conversation: 0, template: 0 },
  { name: 'campaign channel refs', key: inboxCampaignKeys.channels, conversation: 0, template: 0 },
  { name: 'campaign settings', key: inboxCampaignKeys.settings, conversation: 0, template: 0 },
  { name: 'automation channel refs', key: inboxAutomationKeys.channels, conversation: 0, template: 0 },
  { name: 'working hours', key: inboxAutomationKeys.hours, conversation: 0, template: 0 },
  { name: 'department hours', key: inboxAutomationKeys.departmentHours(1), conversation: 0, template: 0 },
  { name: 'automation configuration', key: inboxAutomationKeys.automation(5), conversation: 0, template: 0 },
  { name: 'rule list', key: inboxAutomationKeys.rules, conversation: 0, template: 0 },
  { name: 'rule', key: inboxAutomationKeys.rule(8), conversation: 0, template: 0 },
  { name: 'catalog list', key: inboxCatalogKeys.catalogs, conversation: 0, template: 0 },
  { name: 'catalog', key: inboxCatalogKeys.catalog(6), conversation: 0, template: 0 },
  { name: 'catalog items', key: inboxCatalogKeys.items(6, {}), conversation: 0, template: 0 },
  { name: 'catalog item', key: inboxCatalogKeys.item(20), conversation: 0, template: 0 },
  { name: 'channel commerce', key: inboxCatalogKeys.commerce(5), conversation: 0, template: 0 },
  { name: 'catalog picker', key: inboxCatalogKeys.pick({ conversationId: 3 }, ''), conversation: 0, template: 0 },
  { name: 'external live Meta profile', key: inboxHealthKeys.profile(5), conversation: 0, template: 0 },
  { name: 'external bell', key: ['notifications'], conversation: 0, template: 0 },
  { name: 'unknown future dynamic resource', key: ['inbox', 'future-dynamic', 1], conversation: 1, template: 1 },
]
it.each(['conversation', 'template'] as const)('preserves the complete %s event dependency matrix with native observers', async event => {
  const keys = inboxEventCases.map(row => row.key)
  const { qc, starts, send, stops } = await setup(keys)
  inboxEventCases.forEach((row, index) => {
    if (row.data !== undefined) qc.setQueryData(row.key, row.data)
    starts[index]!.mockResolvedValue({ fresh: row.name })
  })
  try {
    send('liwan/inbox', { ...(event === 'conversation' ? { ids: [3] } : { id: 2 }), event })
    await vi.waitFor(() => {
      for (const [index, row] of inboxEventCases.entries()) {
        expect(starts[index]!.mock.calls.length, row.name).toBe(row[event])
        if (row[event]) expect(qc.getQueryData(row.key), row.name).toEqual({ fresh: row.name })
      }
    })
  } finally { stops.forEach(stop => stop()) }
})

it('coalesces order-event bursts during an old read into one trailing payment reconciliation', async () => {
  vi.useFakeTimers()
  const key = inboxOrderKeys.detail(80)
  const { qc, starts, send, stops } = await setup([key, inboxKeys.messagesOf(4), inboxCatalogKeys.catalogs])
  qc.setQueryData(key, inboxOrder('payable'))
  let release!: (value: object) => void
  starts[0]!.mockImplementationOnce(() => new Promise(resolve => { release = resolve })).mockResolvedValue(inboxOrder('paid'))
  try {
    send('liwan/inbox', { ids: [3], event: 'conversation' })
    await vi.advanceTimersByTimeAsync(0)
    expect(starts[0]).toHaveBeenCalledTimes(1)
    for (let index = 0; index < 100; index++) send('liwan/inbox', { ids: [3], event: 'conversation' })
    await Promise.resolve(); await Promise.resolve()
    expect(starts.map(read => read.mock.calls.length)).toEqual([1, 0, 0])
    release(inboxOrder('payable'))
    await vi.advanceTimersByTimeAsync(BUS_RECORD_REFETCH_MS)
    expect(qc.getQueryData(key)).toEqual(inboxOrder('paid'))
    expect(starts.map(read => read.mock.calls.length)).toEqual([2, 0, 0])
  } finally { stops.forEach(stop => stop()) }
})
function inboxVisibility() {
  const listeners = new Map<string, () => void>()
  const document = { visibilityState: 'visible', addEventListener: (name: string, listener: () => void) => listeners.set(name, listener), removeEventListener: (name: string) => listeners.delete(name) }
  vi.stubGlobal('document', document)
  return { document, show: () => { document.visibilityState = 'visible'; listeners.get('visibilitychange')!() } }
}
it.each(['initial', 'refetch'] as const)('retains a hidden payment event after a pending order %s snapshot settles', async phase => {
  const visibility = inboxVisibility(), key = inboxOrderKeys.detail(80)
  let release!: (value: object) => void
  const oldRead = new Promise<object>(resolve => { release = resolve })
  const { qc, starts, send, stops } = await setup([key, inboxKeys.messagesOf(4), inboxCatalogKeys.catalogs], phase === 'initial' ? () => oldRead : undefined)
  starts[0]!.mockResolvedValue(inboxOrder('paid'))
  try {
    if (phase === 'refetch') {
      qc.setQueryData(key, inboxOrder('payable'))
      starts[0]!.mockImplementationOnce(() => oldRead)
      void qc.refetchQueries({ queryKey: key, exact: true })
      await vi.waitFor(() => expect(starts[0]).toHaveBeenCalledTimes(1))
    }
    visibility.document.visibilityState = 'hidden'
    send('liwan/inbox', { ids: [3], event: 'conversation' })
    await Promise.resolve(); await Promise.resolve()
    release(inboxOrder('payable'))
    await vi.waitFor(() => expect(qc.getQueryState(key)?.fetchStatus).toBe('idle'))
    expect(starts.map(read => read.mock.calls.length)).toEqual([phase === 'initial' ? 0 : 1, 0, 0])
    expect(qc.getQueryData(key)).toEqual(inboxOrder('payable'))
    visibility.show()
    await vi.waitFor(() => expect(qc.getQueryData(key)).toEqual(inboxOrder('paid')))
    expect(starts.map(read => read.mock.calls.length)).toEqual([phase === 'initial' ? 1 : 2, 0, 0])
  } finally { stops.forEach(stop => stop()) }
})
it('keeps an idle hidden order stale without reads until one visible payment catchup', async () => {
  const visibility = inboxVisibility(), key = inboxOrderKeys.detail(80)
  const { qc, starts, send, stops } = await setup([key, inboxKeys.messagesOf(4), inboxCatalogKeys.catalogs])
  qc.setQueryData(key, inboxOrder('payable')); starts[0]!.mockResolvedValue(inboxOrder('paid'))
  try {
    visibility.document.visibilityState = 'hidden'
    send('liwan/inbox', { ids: [3], event: 'conversation' })
    await Promise.resolve(); await Promise.resolve()
    expect(starts.map(read => read.mock.calls.length)).toEqual([0, 0, 0])
    expect(qc.getQueryState(key)?.isInvalidated).toBe(true)
    visibility.show()
    await vi.waitFor(() => expect(qc.getQueryData(key)).toEqual(inboxOrder('paid')))
    expect(starts.map(read => read.mock.calls.length)).toEqual([1, 0, 0])
  } finally { stops.forEach(stop => stop()) }
})
it.each(['queued', 'trailing'] as const)('fences %s payment work from a replacement session client', async phase => {
  const key = inboxOrderKeys.detail(80)
  let release!: (value: object) => void
  const oldRead = new Promise<object>(resolve => { release = resolve })
  const { qc, send, stops } = await setup([key], phase === 'trailing' ? () => oldRead : undefined)
  if (phase === 'queued') qc.setQueryData(key, inboxOrder('payable'))
  send('liwan/inbox', { ids: [3], event: 'conversation' })
  if (phase === 'trailing') {
    await Promise.resolve(); await Promise.resolve()
    expect(qc.getQueryState(key)?.isInvalidated).toBe(true)
  }
  useBus().disconnect()
  const current = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  clients.push(current)
  current.setQueryData(key, inboxOrder('paid'))
  const read = vi.fn(async () => inboxOrder('paid'))
  const stop = new QueryObserver(current, { queryKey: key, queryFn: read }).subscribe(() => {})
  setBusQueryClient(current); await useBus().connect(); socket.onopen?.()
  try {
    if (phase === 'trailing') {
      release(inboxOrder('payable'))
      await vi.waitFor(() => expect(qc.getQueryState(key)?.fetchStatus).toBe('idle'))
    }
    await Promise.resolve(); await Promise.resolve(); await Promise.resolve()
    expect(read).not.toHaveBeenCalled()
    expect(current.getQueryData(key)).toEqual(inboxOrder('paid'))
  } finally { stop(); stops.forEach(stop => stop()) }
})

it('marks a disabled manual preview stale on a template update without issuing a preview request', async () => {
  const { qc, send } = await setup([])
  const key = [...inboxCampaignKeys.campaigns, 'preview', {}]
  const read = vi.fn(async () => ({ body: 'preview' }))
  const stop = new QueryObserver(qc, { queryKey: key, enabled: false, queryFn: read }).subscribe(() => {})
  try {
    send('liwan/inbox', { id: 2, event: 'template' })
    await vi.waitFor(() => expect(qc.getQueryState(key)?.isInvalidated).toBe(true))
    expect(read).not.toHaveBeenCalled()
    expect(qc.getQueryData(key)).toBeUndefined()
  } finally { stop() }
})

/** Reads answer with the version the server had when they started, `readMs` later. */
function recordReads(start: Awaited<ReturnType<typeof setup>>['starts'][number], server: { version: number }, readMs: number) {
  const startedAt: number[] = []
  start.mockImplementation(() => {
    startedAt.push(Date.now())
    const snapshot = { version: server.version }
    return new Promise(resolve => { setTimeout(() => resolve(snapshot), readMs) })
  })
  return startedAt
}

const SLOW_READ_MS = 20_000
it.each([
  { load: '100 inbox events over 10 s', type: 'liwan/inbox', payload: { ids: [3], event: 'conversation' }, record: inboxKeys.messagesOf(3), collection: ['inbox', 'conversations', {}], events: 100, everyMs: 100, readMs: 20 },
  { load: '5 inbox events a second for 60 s', type: 'liwan/inbox', payload: { ids: [3], event: 'conversation' }, record: inboxKeys.messagesOf(3), collection: ['inbox', 'conversations', {}], events: 300, everyMs: 200, readMs: 20 },
  { load: '5 inbox events a second with slow reads', type: 'liwan/inbox', payload: { ids: [3], event: 'conversation' }, record: inboxKeys.messagesOf(3), collection: ['inbox', 'conversations', {}], events: 300, everyMs: 200, readMs: SLOW_READ_MS },
  { load: '5 chat events a second for 60 s', type: 'liwan/chat', payload: { id: 3, event: 'message_created' }, record: ['chat', 7, 'messages', 3, {}], collection: ['chat', 7, 'list'], events: 300, everyMs: 200, readMs: 20 },
  { load: '5 task events a second for 60 s: timeline and list', type: 'liwan/task', payload: { id: 3, event: 'updated' }, record: ['tasks', 'timeline', 3], collection: ['tasks', 'list', {}], events: 300, everyMs: 200, readMs: 20 },
  { load: '5 task events a second for 60 s: detail and summary', type: 'liwan/task', payload: { id: 3, event: 'updated' }, record: ['tasks', 'detail', 3], collection: ['tasks', 'summary', {}], events: 300, everyMs: 200, readMs: 20 },
  { load: '5 task events a second for 60 s: timeline and attention', type: 'liwan/task', payload: { id: 3, event: 'updated' }, record: ['tasks', 'timeline', 3], collection: ['tasks', 'attention', {}], events: 300, everyMs: 200, readMs: 20 },
  { load: '5 task events a second for 60 s: detail and projects', type: 'liwan/task', payload: { id: 3, event: 'updated' }, record: ['tasks', 'detail', 3], collection: projectKeys.summary({}), events: 300, everyMs: 200, readMs: 20 },
])('bounds reads per query by time and still reflects the last event ($load)', async ({ type, payload, record, collection, events, everyMs, readMs }) => {
  vi.useFakeTimers()
  const { qc, starts, send, stops } = await setup([record, collection])
  qc.setQueryData(['tasks', 'detail', 3], { id: 3 })
  const server = { version: 0 }
  const queries = [{ key: record, intervalMs: BUS_RECORD_REFETCH_MS }, { key: collection, intervalMs: BUS_COLLECTION_REFETCH_MS }]
    .map((query, index) => ({ ...query, startedAt: recordReads(starts[index]!, server, readMs) }))
  try {
    const firstEventAt = Date.now()
    for (let index = 0; index < events; index++) {
      server.version++
      send(type, payload)
      await vi.advanceTimersByTimeAsync(everyMs)
    }
    const elapsed = Date.now() - firstEventAt
    for (const { startedAt, intervalMs } of queries) {
      expect(startedAt[0]).toBe(firstEventAt)
      expect(startedAt.length).toBeLessThanOrEqual(1 + Math.floor(elapsed / intervalMs))
    }
    await vi.advanceTimersByTimeAsync(2 * (BUS_COLLECTION_REFETCH_MS + SLOW_READ_MS))
    const lastEventAt = firstEventAt + (events - 1) * everyMs
    for (const { key, startedAt, intervalMs } of queries) {
      expect(startedAt.at(-1)).toBeGreaterThanOrEqual(lastEventAt)
      startedAt.slice(1).forEach((at, index) => {
        expect(at - startedAt[index]!).toBeGreaterThanOrEqual(intervalMs)
        expect(at - startedAt[index]!).toBeLessThanOrEqual(Math.max(intervalMs, readMs))
      })
      expect(qc.getQueryData(key)).toEqual({ version: events })
    }
  } finally { stops.forEach(stop => stop()) }
})

it('shares a task read already in flight, then reads again because its snapshot may predate the event', async () => {
  vi.useFakeTimers()
  const key = ['tasks', 'detail', 1]
  const { qc, starts, send, stops } = await setup([key])
  let release!: (value: object) => void
  starts[0]!.mockImplementationOnce(() => new Promise(resolve => { release = resolve })).mockResolvedValue({ version: 'post-event' })
  try {
    void qc.refetchQueries({ queryKey: key })
    send('liwan/task', { id: 1, event: 'updated' })
    await vi.advanceTimersByTimeAsync(BUS_COLLECTION_REFETCH_MS)
    expect(starts[0]).toHaveBeenCalledTimes(1)
    release({ version: 'pre-event' })
    await vi.advanceTimersByTimeAsync(0)
    expect(starts[0]).toHaveBeenCalledTimes(2)
    expect(qc.getQueryData(key)).toEqual({ version: 'post-event' })
  } finally { stops.forEach(stop => stop()) }
})

it.each(['before', 'after'] as const)('keeps a trailing read that falls due in a hidden tab stale, with one catchup on return (last event %s hiding)', async moment => {
  vi.useFakeTimers()
  const visibility = inboxVisibility(), key = inboxKeys.messagesOf(3)
  const { qc, starts, send, stops } = await setup([key])
  const event = () => send('liwan/inbox', { ids: [3], event: 'conversation' })
  try {
    event()
    await vi.advanceTimersByTimeAsync(1_000)
    if (moment === 'before') event()
    await vi.advanceTimersByTimeAsync(0)
    visibility.document.visibilityState = 'hidden'
    if (moment === 'after') event()
    await vi.advanceTimersByTimeAsync(BUS_COLLECTION_REFETCH_MS)
    expect(starts[0]).toHaveBeenCalledTimes(1)
    expect(qc.getQueryState(key)?.isInvalidated).toBe(true)
    visibility.show()
    await vi.advanceTimersByTimeAsync(BUS_COLLECTION_REFETCH_MS)
    expect(starts[0]).toHaveBeenCalledTimes(2)
    expect(qc.getQueryState(key)?.isInvalidated).toBe(false)
  } finally { stops.forEach(stop => stop()) }
})

it('keeps reading task queries in a hidden tab, at the same pace', async () => {
  vi.useFakeTimers()
  const visibility = inboxVisibility()
  const { starts, send, stops } = await setup([['tasks', 'timeline', 1]])
  try {
    visibility.document.visibilityState = 'hidden'
    send('liwan/task', { id: 1, event: 'updated' })
    await vi.advanceTimersByTimeAsync(0)
    expect(starts[0]).toHaveBeenCalledTimes(1)
    send('liwan/task', { id: 1, event: 'updated' })
    await vi.advanceTimersByTimeAsync(BUS_RECORD_REFETCH_MS)
    expect(starts[0]).toHaveBeenCalledTimes(2)
  } finally { stops.forEach(stop => stop()) }
})

it.each(['logout', 'query client change'] as const)('reads nothing that was still scheduled after a %s', async reason => {
  vi.useFakeTimers()
  const { qc, starts, send, stops } = await setup([inboxKeys.messagesOf(3), ['tasks', 'list', {}]])
  qc.setQueryData(['tasks', 'detail', 1], { id: 1 })
  const events = () => { send('liwan/inbox', { ids: [3], event: 'conversation' }); send('liwan/task', { id: 1, event: 'updated' }) }
  try {
    events()
    await vi.advanceTimersByTimeAsync(1_000)
    events()
    await vi.advanceTimersByTimeAsync(0)
    if (reason === 'logout') useBus().disconnect()
    else setBusQueryClient(new QueryClient())
    await vi.advanceTimersByTimeAsync(2 * BUS_COLLECTION_REFETCH_MS)
    expect(starts.map(read => read.mock.calls.length)).toEqual([1, 1])
    expect(qc.getQueryState(['tasks', 'list', {}])?.isInvalidated).toBe(true)
  } finally { stops.forEach(stop => stop()) }
})

it('still reads the last task event when the socket reconnects before the read is due', async () => {
  vi.useFakeTimers()
  const { qc, starts, send, stops } = await setup([['tasks', 'list', {}]])
  qc.setQueryData(['tasks', 'detail', 1], { id: 1 })
  try {
    send('liwan/task', { id: 1, event: 'updated' })
    await vi.advanceTimersByTimeAsync(1_000)
    send('liwan/task', { id: 1, event: 'updated' })
    await vi.advanceTimersByTimeAsync(0)
    await useBus().connect(); socket.onopen?.()
    await vi.advanceTimersByTimeAsync(BUS_COLLECTION_REFETCH_MS)
    expect(starts[0]).toHaveBeenCalledTimes(2)
  } finally { stops.forEach(stop => stop()) }
})
