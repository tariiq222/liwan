import { computed, ref } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const options: { infinite?: any; mutation?: any } = {}
const client = { invalidateQueries: vi.fn(async () => {}) }
// The mocked infinite query holds the pages a test sets and replays them from `fetchNextPage`/`refetch`.
const query = {
  data: ref<{ pages: any[] } | undefined>(undefined),
  fetchNextPage: vi.fn(async () => ({})),
  refetch: vi.fn(async () => ({})),
}
const api = vi.fn()
vi.mock('@tanstack/vue-query', () => ({
  useInfiniteQuery: (value: any) => { options.infinite = value; return query },
  useMutation: (value: any) => (options.mutation = value),
  useQuery: (value: any) => value,
  useQueryClient: () => client,
}))
vi.mock('../useTasks', () => ({ PAGE: 50, taskKeys: { timeline: (id: number) => ['tasks', 'timeline', id] } }))
vi.stubGlobal('computed', computed)
vi.stubGlobal('ref', ref)
vi.stubGlobal('useApi', () => ({ $api: api }))

const { useTimeline, usePostComment } = await import('../useTimeline')

const entry = (id: number) => ({ id, kind: 'comment' })
const pageOf = (ids: number[], total: number) => ({ items: ids.map(entry), total })
const range = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, index) => from + index)

beforeEach(() => {
  vi.clearAllMocks()
  query.data.value = undefined
})

describe('useTimeline paging', () => {
  it('asks for the next offset while the conversation has more entries', () => {
    useTimeline(ref(1))
    expect(options.infinite.getNextPageParam(pageOf(range(1, 50), 120), [pageOf(range(1, 50), 120)])).toBe(50)
    const all = [pageOf(range(1, 50), 120), pageOf(range(51, 100), 120), pageOf(range(101, 120), 120)]
    expect(options.infinite.getNextPageParam(all[2], all)).toBeUndefined()
  })

  it('has no offset ceiling: entries past ten thousand stay reachable', () => {
    useTimeline(ref(1))
    const loaded = Array.from({ length: 204 }, (_, index) => pageOf(range(index * 50 + 1, index * 50 + 50), 12_000))
    expect(options.infinite.getNextPageParam(loaded.at(-1), loaded)).toBe(10_200)
  })

  it('stops on an empty page even when the total says there is more', () => {
    useTimeline(ref(1))
    const pages = [pageOf(range(1, 50), 120), pageOf([], 120)]
    expect(options.infinite.getNextPageParam(pages[1], pages)).toBeUndefined()
  })

  it('keys and asks the server per filter', async () => {
    const filter = ref<'all' | 'comments' | 'log'>('all')
    useTimeline(ref(4), filter)
    expect(options.infinite.queryKey.value).toEqual(['tasks', 'timeline', 4, 'entries', 'all'])
    await options.infinite.queryFn({ pageParam: 0, signal: undefined })
    expect(api).toHaveBeenLastCalledWith('/api/v1/tasks/4/timeline', expect.objectContaining({ query: { limit: 50, offset: 0, kind: undefined } }))
    filter.value = 'comments'
    expect(options.infinite.queryKey.value).toEqual(['tasks', 'timeline', 4, 'entries', 'comments'])
    await options.infinite.queryFn({ pageParam: 50, signal: undefined })
    expect(api).toHaveBeenLastCalledWith('/api/v1/tasks/4/timeline', expect.objectContaining({ query: { limit: 50, offset: 50, kind: 'comment' } }))
    filter.value = 'log'
    await options.infinite.queryFn({ pageParam: 0, signal: undefined })
    expect(api).toHaveBeenLastCalledWith('/api/v1/tasks/4/timeline', expect.objectContaining({ query: { limit: 50, offset: 0, kind: 'tracking' } }))
  })
})

describe('useTimeline drift between pages', () => {
  it('leaves a consistent next page alone', async () => {
    const { fetchNextPage } = useTimeline(ref(1))
    query.fetchNextPage.mockImplementationOnce(async () => {
      query.data.value = { pages: [pageOf(range(1, 50), 51), pageOf([51], 51)] }
      return {}
    })
    await fetchNextPage()
    expect(query.refetch).not.toHaveBeenCalled()
  })

  it('reloads every page when a comment was posted before Load more (repeated entry, bigger total)', async () => {
    const { fetchNextPage } = useTimeline(ref(1))
    // 50 of 51 loaded; entry 52 is posted; offset 50 now repeats the old 50th entry.
    query.data.value = { pages: [pageOf(range(2, 51), 51)] }
    query.fetchNextPage.mockImplementationOnce(async () => {
      query.data.value = { pages: [pageOf(range(2, 51), 51), pageOf([2, 1], 52)] }
      return {}
    })
    query.refetch.mockImplementationOnce(async () => {
      query.data.value = { pages: [pageOf(range(3, 52), 52), pageOf([2, 1], 52)] }
      return {}
    })
    await fetchNextPage()
    expect(query.refetch).toHaveBeenCalledOnce()
    const ids = query.data.value!.pages.flatMap(page => page.items.map((item: any) => item.id))
    expect(new Set(ids).size).toBe(52)
    expect(ids).toContain(52)
  })

  it('reloads every page when an entry was deleted before Load more (smaller total, skipped entry)', async () => {
    const { fetchNextPage } = useTimeline(ref(1))
    // 50 of 51 loaded; the newest entry is deleted; offset 50 now starts after the entry that slid into the gap.
    query.fetchNextPage.mockImplementationOnce(async () => {
      query.data.value = { pages: [pageOf(range(2, 51), 51), pageOf([], 50)] }
      return {}
    })
    query.refetch.mockImplementationOnce(async () => {
      query.data.value = { pages: [pageOf(range(1, 50), 50)] }
      return {}
    })
    await fetchNextPage()
    expect(query.refetch).toHaveBeenCalledOnce()
    const ids = query.data.value!.pages.flatMap(page => page.items.map((item: any) => item.id))
    expect(ids).toContain(1)
    expect(ids).toHaveLength(50)
  })
})

describe('usePostComment', () => {
  it('refetches the loaded timeline of every filter instead of patching it, and settles with the refetch', async () => {
    let refetched = false
    client.invalidateQueries.mockImplementationOnce(async () => { refetched = true })
    usePostComment()
    await options.mutation.onSuccess(entry(999), { id: 7 })
    expect(client.invalidateQueries).toHaveBeenCalledExactlyOnceWith({ queryKey: ['tasks', 'timeline', 7, 'entries'] })
    expect(refetched).toBe(true)
  })
})
