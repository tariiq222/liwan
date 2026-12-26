import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { QueryClient, QueryObserver } from '@tanstack/vue-query'
import { clearBusRefetches, invalidateFromBus } from '../busRefetchThrottle'

const INTERVAL_MS = 1_000
const key = ['record', 1]
let client: QueryClient
let stop: (() => void) | undefined

beforeEach(() => {
  vi.useFakeTimers()
  client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity, gcTime: Infinity } } })
})
afterEach(() => { stop?.(); stop = undefined; clearBusRefetches(); client.clear(); vi.useRealTimers() })

async function observe() {
  const read = vi.fn(async (): Promise<object> => ({}))
  stop = new QueryObserver(client, { queryKey: key, queryFn: read }).subscribe(() => {})
  await vi.advanceTimersByTimeAsync(0)
  read.mockClear()
  return read
}
async function event(mayRead = () => true) {
  invalidateFromBus(client, { queryKey: key }, () => ({ intervalMs: INTERVAL_MS, mayRead }))
  await vi.advanceTimersByTimeAsync(0)
}

it('marks the query stale before any read starts', async () => {
  const read = await observe()
  invalidateFromBus(client, { queryKey: key }, () => ({ intervalMs: INTERVAL_MS, mayRead: () => true }))
  expect(client.getQueryState(key)?.isInvalidated).toBe(true)
  expect(read).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(0)
  expect(read).toHaveBeenCalledTimes(1)
})

it('reads at once again when the previous read is an interval old', async () => {
  const read = await observe()
  await event()
  await vi.advanceTimersByTimeAsync(INTERVAL_MS)
  await event()
  expect(read).toHaveBeenCalledTimes(2)
})

it('keeps nothing once a query is idle past its interval', async () => {
  await observe()
  await event()
  expect(vi.getTimerCount()).toBe(1)
  await vi.advanceTimersByTimeAsync(INTERVAL_MS)
  expect(vi.getTimerCount()).toBe(0)
})

it('drops the scheduled read of a query that left the cache', async () => {
  const read = await observe()
  await event()
  await event()
  client.removeQueries({ queryKey: key })
  await vi.advanceTimersByTimeAsync(2 * INTERVAL_MS)
  expect(read).toHaveBeenCalledTimes(1)
  expect(vi.getTimerCount()).toBe(0)
})

it('holds no timer for an inactive query and leaves it stale for its next mount', async () => {
  client.setQueryData(key, {})
  await event()
  expect(vi.getTimerCount()).toBe(0)
  expect(client.getQueryState(key)?.isInvalidated).toBe(true)
})

it('still reads the event when the read it waited for fails', async () => {
  const read = await observe()
  let fail!: (error: Error) => void
  read.mockImplementationOnce(() => new Promise((_resolve, reject) => { fail = reject }))
  void client.refetchQueries({ queryKey: key })
  await event()
  expect(read).toHaveBeenCalledTimes(1)
  fail(new Error('offline'))
  await vi.advanceTimersByTimeAsync(0)
  expect(read).toHaveBeenCalledTimes(2)
})

it('marks the query stale again when an event during a read may not be read yet', async () => {
  const read = await observe()
  let release!: (value: object) => void
  read.mockImplementationOnce(() => new Promise(resolve => { release = resolve }))
  void client.refetchQueries({ queryKey: key })
  await event(() => false)
  release({})
  await vi.advanceTimersByTimeAsync(INTERVAL_MS)
  expect(read).toHaveBeenCalledTimes(1)
  expect(client.getQueryState(key)?.isInvalidated).toBe(true)
})
