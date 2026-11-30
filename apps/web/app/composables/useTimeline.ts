import type { Ref } from 'vue'
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { ThreadTaskListSchema, TimelineEntrySchema, TimelinePageSchema } from '@liwan/contracts'
import { PAGE, taskKeys } from './useTasks'
import type { ActivityFilter } from '../utils/taskActivityFeed'

const KIND_OF_FILTER = { all: undefined, comments: 'comment', log: 'tracking' } as const

// Offset-paged, newest first: each page is the next `PAGE` entries and `total` is the size of what the filter
// keeps. The filter is asked of the server (`kind`), so the Comments tab pages through comments alone instead of
// searching the newest entries for them.
export function useTimeline(id: Ref<number | null>, filter: Ref<ActivityFilter> = ref('all')) {
  const { $api } = useApi()
  const query = useInfiniteQuery({
    queryKey: computed(() => [...taskKeys.timeline(id.value ?? 0), 'entries', filter.value] as const),
    enabled: computed(() => !!id.value),
    queryFn: ({ pageParam, signal }) =>
      $api(`/api/v1/tasks/${id.value}/timeline`, {
        query: { limit: PAGE, offset: pageParam, kind: KIND_OF_FILTER[filter.value] }, signal, schema: TimelinePageSchema,
      }),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => {
      if (!last.items.length) return undefined
      const loaded = pages.reduce((n, page) => n + page.items.length, 0)
      return loaded < last.total ? loaded : undefined
    },
  })

  // Offsets are positions, so an entry posted or deleted between two requests shifts every later page: the next page
  // then repeats an entry already loaded (a post) or skips one (a delete). Either shows as a changed total or a
  // repeated id, and the loaded pages are fetched again from the start so the feed is whole and without repeats.
  async function fetchNextPage(...args: Parameters<typeof query.fetchNextPage>) {
    const result = await query.fetchNextPage(...args)
    const pages = query.data.value?.pages ?? []
    const last = pages.at(-1)
    if (pages.length >= 2 && last) {
      const earlier = new Set(pages.slice(0, -1).flatMap(page => page.items.map(item => item.id)))
      if (last.total !== pages[0]!.total || last.items.some(item => earlier.has(item.id))) await query.refetch()
    }
    return result
  }

  return { ...query, fetchNextPage }
}

// Relatives a comment may reference with `/`: the task family sharing this conversation.
export function useThreadTasks(id: Ref<number | null>, enabled: Ref<boolean> = ref(true)) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => [...taskKeys.timeline(id.value ?? 0), 'thread-tasks'] as const),
    enabled: computed(() => !!id.value && enabled.value),
    queryFn: () => $api(`/api/v1/tasks/${id.value}/thread-tasks`, { schema: ThreadTaskListSchema }),
  })
}

// A posted comment refetches the loaded pages of every filter instead of patching them: the new entry shifts every
// offset by one, and a next-page request still in flight would write its pre-comment pages over a
// patch. The refetch cancels that request, and the mutation settles once the comment is in the feed.
export function usePostComment() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: ({ id, body, mentions = [], taskRefs = [] }: { id: number; body: string; mentions?: number[]; taskRefs?: number[] }) =>
      $api(`/api/v1/tasks/${id}/comments`, { method: 'POST', body: { body, mentions, task_refs: taskRefs }, schema: TimelineEntrySchema }),
    onSuccess: (_entry, { id }) => qc.invalidateQueries({ queryKey: [...taskKeys.timeline(id), 'entries'] }),
  })
}
