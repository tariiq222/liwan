import { describe, expect, it } from 'vitest'
import { readJourneyPages } from '../app/components/platform-center/customers/customerTimeline'
import { createJourneyCollector, journeySnapshotCurrent } from '../app/components/platform-center/customers/journeyAccess'

const fresh = () => ({ customerId: 7, accessKey: 'read', sources: [] as { events: { id: string }[]; complete: boolean }[], failures: [] as string[], ownershipComplete: true, crmComplete: true })

describe('journey source authorization', () => {
  it('discards earlier successful logs when a later source refuses authorization', async () => {
    for (const refusal of [{ status: 403 }, { statusCode: 401 }, { response: { status: 403 } }]) {
      const snapshot = fresh()
      const collect = createJourneyCollector(snapshot, new AbortController().signal)
      await collect('first subscription', async () => { snapshot.sources.push({ events: [{ id: 'private' }], complete: true }) })
      await expect(collect('second subscription', async () => { throw refusal })).rejects.toBe(refusal)
      expect(snapshot.sources).toEqual([])
      expect(snapshot.ownershipComplete).toBe(false)
      expect(snapshot.crmComplete).toBe(false)
      expect(journeySnapshotCurrent({ ...fresh(), sources: [{ events: [{ id: 'cached' }], complete: true }] }, 7, 'read', refusal)).toBeUndefined()
    }
  })
  it('does not retain a concurrent result that finishes after an authorization refusal', async () => {
    const snapshot = fresh()
    const collect = createJourneyCollector(snapshot, new AbortController().signal)
    let finish!: () => void
    const waiting = new Promise<void>(resolve => { finish = resolve })
    const slow = collect('slow', async () => { await waiting; snapshot.sources.push({ events: [{ id: 'late' }], complete: true }) })
    const refusal = { response: { status: 401 } }
    await expect(collect('denied', async () => { throw refusal })).rejects.toBe(refusal)
    finish()
    await expect(slow).rejects.toBe(refusal)
    expect(snapshot.sources).toEqual([])
  })
  it('retains available data for a transport failure and admits a matching successful snapshot', async () => {
    const snapshot = fresh()
    const collect = createJourneyCollector(snapshot, new AbortController().signal)
    await collect('temporary', async () => { throw new Error('network') })
    expect(snapshot.failures).toEqual(['temporary'])
    expect(journeySnapshotCurrent(snapshot, 7, 'read', null)).toBe(snapshot)
    expect(journeySnapshotCurrent(snapshot, 8, 'read', null)).toBeUndefined()
  })
})

describe('stable journey offset pages', () => {
  it('rejects duplicate ids inside the first page before claiming completion', async () => {
    expect(await readJourneyPages(async () => ({ items: [{ id: 3 }, { id: 3 }], total: 2 }))).toEqual({ items: [], complete: false })
  })
  it('stops on repeated and mixed overlapping pages without admitting their new ids', async () => {
    for (const next of [[{ id: 3 }, { id: 2 }], [{ id: 2 }, { id: 1 }]]) {
      const offsets: number[] = []
      const source = await readJourneyPages(async offset => { offsets.push(offset); return { items: offset ? next : [{ id: 3 }, { id: 2 }], total: 4 } })
      expect(offsets).toEqual([0, 2])
      expect(source).toEqual({ items: [{ id: 3 }, { id: 2 }], complete: false })
    }
  })
  it('does not admit a shifted page when its total changes', async () => {
    const offsets: number[] = []
    const source = await readJourneyPages(async offset => { offsets.push(offset); return offset ? { items: [{ id: 1 }], total: 3 } : { items: [{ id: 3 }, { id: 2 }], total: 4 } })
    expect(offsets).toEqual([0, 2])
    expect(source).toEqual({ items: [{ id: 3 }, { id: 2 }], complete: false })
  })
  it('rejects count overflow on the first or a later page and handles an empty source', async () => {
    expect(await readJourneyPages(async () => ({ items: [{ id: 1 }, { id: 2 }], total: 1 }))).toEqual({ items: [], complete: false })
    const source = await readJourneyPages(async offset => offset ? { items: [{ id: 2 }, { id: 3 }], total: 2 } : { items: [{ id: 1 }], total: 2 })
    expect(source).toEqual({ items: [{ id: 1 }], complete: false })
    expect(await readJourneyPages(async () => ({ items: [], total: 0 }))).toEqual({ items: [], complete: true })
  })
})

import { QueryClient } from '@tanstack/vue-query'

it('hides the real query cache after denial and throughout a pending authorized retry', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  try {
    const previous = fresh()
    previous.sources.push({ events: [{ id: 'cached private log' }], complete: true })
    const queryKey = ['journey authorization regression']
    await client.fetchQuery({ queryKey, queryFn: async () => previous })
    const refusal = { statusCode: 403 }
    await expect(client.fetchQuery({ queryKey, queryFn: async () => { throw refusal } })).rejects.toBe(refusal)
    const failed = client.getQueryState<typeof previous>(queryKey)!
    expect(failed.data).toBe(previous)
    expect(journeySnapshotCurrent(failed.data, 7, 'read', failed.error)).toBeUndefined()
    let finish!: (snapshot: typeof previous) => void
    const retry = client.fetchQuery({ queryKey, queryFn: () => new Promise<typeof previous>(resolve => { finish = resolve }) })
    const pending = client.getQueryState<typeof previous>(queryKey)!
    expect(journeySnapshotCurrent(pending.data, 7, 'read', pending.error)).toBeUndefined()
    finish(fresh())
    await retry
    const recovered = client.getQueryState<typeof previous>(queryKey)!
    expect(journeySnapshotCurrent(recovered.data, 7, 'read', recovered.error)).toBe(recovered.data)
  } finally { client.clear() }
})
