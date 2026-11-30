import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { loadSetup } from './harness'

function entry(id: number) {
  return { id, kind: 'comment', date: '2030-01-01T00:00:00Z', body_html: `<p>${id}</p>` }
}

const seen: { filter?: { value: string } } = {}

function load(pages: { items: ReturnType<typeof entry>[]; total: number }[] | undefined, failure: { error?: Error; nextPage?: boolean; hasNextPage?: boolean } = {}) {
  const fetchNextPage = vi.fn()
  const refetch = vi.fn()
  const bindings = {
    _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref,
    useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true),
    useTimeline: (_id: unknown, filterRef: { value: string }) => (seen.filter = filterRef, {
      data: Vue.ref(pages && { pages, pageParams: pages.map((_, index) => index * 2) }),
      error: Vue.ref(failure.error ?? null), refetch, isLoading: Vue.ref(false), isFetching: Vue.ref(false),
      hasNextPage: Vue.ref(failure.hasNextPage ?? false), isFetchingNextPage: Vue.ref(false),
      isFetchNextPageError: Vue.ref(failure.nextPage ?? false), fetchNextPage,
    }),
    activityFeed: (items: unknown[]) => items, CommentComposer: {}, RecordBlock: {}, Timeline: {},
  }
  const { state, stop } = loadSetup(import.meta.dirname, '../TaskActivity.vue', 'task-activity', bindings, { task: { id: 5, can_write: false } })
  return { state, fetchNextPage, refetch, stop }
}

describe('task activity paging', () => {
  it('feeds every loaded page into one feed', () => {
    const v = load([{ items: [entry(4), entry(3)], total: 4 }, { items: [entry(2), entry(1)], total: 4 }])
    expect((v.state.entries.value as { id: number }[]).map(item => item.id)).toEqual([4, 3, 2, 1])
    v.stop()
  })

  it('exposes the next-page loader of the timeline query', () => {
    const v = load([{ items: [entry(2)], total: 3 }], { hasNextPage: true })
    expect(v.state.hasNextPage.value).toBe(true)
    v.state.fetchNextPage()
    expect(v.fetchNextPage).toHaveBeenCalledOnce()
    v.stop()
  })

  it('keeps the loaded history when the next page fails and retries that page', () => {
    const v = load([{ items: [entry(4), entry(3)], total: 4 }], { error: new Error('offline'), nextPage: true, hasNextPage: true })
    expect(v.state.firstLoadError.value).toBeNull()
    expect((v.state.entries.value as { id: number }[]).map(item => item.id)).toEqual([4, 3])
    v.state.retryLoad()
    expect(v.fetchNextPage).toHaveBeenCalledOnce()
    expect(v.refetch).not.toHaveBeenCalled()
    v.stop()
  })

  it('keeps the loaded history when a refetch fails and retries the whole feed', () => {
    const v = load([{ items: [entry(1)], total: 1 }], { error: new Error('offline') })
    expect(v.state.firstLoadError.value).toBeNull()
    v.state.retryLoad()
    expect(v.refetch).toHaveBeenCalledOnce()
    expect(v.fetchNextPage).not.toHaveBeenCalled()
    v.stop()
  })

  it('shows the error state only when the first load fails', () => {
    const failure = new Error('offline')
    const v = load(undefined, { error: failure })
    expect(v.state.firstLoadError.value).toBe(failure)
    v.stop()
  })

  it('hands its filter to the timeline query so each tab pages the server by kind', () => {
    const v = load([{ items: [entry(4)], total: 9 }], { hasNextPage: true })
    expect(seen.filter).toBeDefined()
    expect(seen.filter!.value).toBe('all')
    v.state.filter.value = 'comments'
    expect(seen.filter!.value).toBe('comments')
    v.stop()
  })

  it('labels an empty Comments tab as empty only from what the server returned for comments', () => {
    const v = load([{ items: [], total: 0 }])
    v.state.filter.value = 'comments'
    expect(v.state.entries.value).toEqual([])
    expect(v.state.emptyLabel.value).toBe('tasks.activity.emptyComments')
    v.stop()
  })
})
