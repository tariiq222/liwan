import type { TaskListParams } from '@/composables/useTasks'
import { sessionIdentityKey } from '@/utils/sessionExpiry'

// Single source of truth for the "my tasks" filter state so every consumer
// (the table's own toolbar, and the detail page's prev/next lookup) reads
// the exact same localStorage-backed ref/key/defaults rather than each
// re-declaring its own — a second declaration with different defaults would
// silently desync from what the table actually queried with.
// The key carries the user and company: project and assignee ids mean nothing in another branch or to the next
// user. A change of either remounts the private view, so the key is read once.
export function useTaskFilters() {
  const { me } = useMe()
  return useLocalStorage<TaskListParams>(`liwan.tasks.filters:${sessionIdentityKey(me.value)}`, { closed: false }, { mergeDefaults: true, initOnMounted: true })
}
