<script setup lang="ts">
import type { TaskDetail } from '@liwan/contracts'
import { useTimeline } from '@/composables/useTimeline'
import { activityFeed, type ActivityFilter } from '@/utils/taskActivityFeed'
import CommentComposer from './CommentComposer.vue'
import RecordBlock from '../records/RecordBlock.vue'
import Timeline from './Timeline.vue'

// One timeline query feeds one feed: comments and the log of field changes in time order, a segmented filter
// (all / comments / log) over it, and the composer at the bottom.
const props = defineProps<{ task: TaskDetail }>()
const { t } = useI18n()

const idRef = computed(() => props.task.id)
const filter = ref<ActivityFilter>('all')
const { data: timeline, error, refetch, isLoading, isFetching, hasNextPage, isFetchingNextPage, isFetchNextPageError, fetchNextPage } = useTimeline(idRef, filter)
const hydrated = useHydrated()
const entries = computed(() => activityFeed(timeline.value?.pages.flatMap(page => page.items) ?? [], filter.value))
const filters = computed(() => [
  { value: 'all', label: t('tasks.activity.filterAll'), testId: 'activity-filter-all' },
  { value: 'comments', label: t('tasks.detail.commentsTitle'), testId: 'activity-filter-comments' },
  { value: 'log', label: t('tasks.detail.logTitle'), testId: 'activity-filter-log' },
])
// A failure after history is on screen (a next page, or the refetch that follows a comment) keeps that
// history: only a first load with nothing to show replaces the feed with the error state.
// Both buttons wait for any fetch in flight: asking for a page during the refetch that follows a comment
// would cancel that refetch and append to the pages from before the comment.
const firstLoadError = computed(() => timeline.value ? null : error.value)
function retryLoad() {
  if (isFetchNextPageError.value) fetchNextPage()
  else refetch()
}
const emptyLabel = computed(() => t(filter.value === 'log' ? 'tasks.activity.empty' : filter.value === 'comments' ? 'tasks.activity.emptyComments' : 'tasks.activity.emptyAll'))
</script>

<template>
  <RecordBlock id="activity" data-testid="task-activity" :title="t('tasks.drawer.activity')">
    <template #actions>
      <SharedSegmentedControl v-model="filter" :items="filters" :label="t('tasks.activity.filter')" data-testid="task-activity-filter" />
    </template>
    <SharedPageState :loading="isLoading" :error="firstLoadError" @retry="refetch">
      <Timeline data-testid="task-activity-feed" :entries="entries" :task-id="task.id" :empty-label="emptyLabel" />
      <div v-if="error" class="grid justify-items-center gap-2 pt-3" role="alert" data-testid="task-activity-error">
        <p class="text-sm text-error">{{ t('tasks.activity.loadError') }}</p>
        <UButton
          color="neutral"
          variant="outline"
          size="sm"
          data-testid="task-activity-retry"
          :disabled="!hydrated || isFetching"
          :loading="isFetching"
          :label="t('app.retry')"
          @click="retryLoad"
        />
      </div>
      <div v-else-if="hasNextPage" class="flex justify-center pt-3">
        <UButton
          color="neutral"
          variant="outline"
          size="sm"
          data-testid="task-activity-more"
          :disabled="!hydrated || isFetching"
          :loading="isFetchingNextPage"
          :label="t('app.loadMore')"
          @click="fetchNextPage()"
        />
      </div>
    </SharedPageState>
    <CommentComposer v-if="task.can_write" :key="task.id" :task-id="task.id" />
  </RecordBlock>
</template>
