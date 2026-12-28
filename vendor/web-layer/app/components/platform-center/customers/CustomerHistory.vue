<script setup lang="ts">
import { formatLiwanDate, formatLiwanDateTime } from '@liwan/ui/app/composables/calendarDate'
import { chronologicalPage, type JourneyEvent, type JourneySource } from './customerTimeline'

const props = defineProps<{ customerId: number; sources: JourneySource[]; loading: boolean; fetching: boolean; error: unknown }>()
const emit = defineEmits<{ retry: [] }>()
const { t, te } = useI18n()
const hydrated = useHydrated()
const page = ref(1)
const PAGE_SIZE = 20
const history = computed(() => chronologicalPage(props.sources, page.value, PAGE_SIZE))
const pages = computed(() => Math.max(1, Math.ceil(history.value.total / PAGE_SIZE)))
watch(() => props.customerId, () => { page.value = 1 })
watch(pages, count => { if (page.value > count) page.value = count })
const date = (at: string) => at.length === 10 ? formatLiwanDate(at) : formatLiwanDateTime(at)
const label = (event: JourneyEvent) => {
  const key = `platformCenterJourney.events.${event.kind}`
  return te(key) ? t(key) : t('platformCenterJourney.events.other')
}
const state = (event: JourneyEvent, value: string | null | undefined) => {
  if (!value) return '—'
  const key = `platformCenterJourney.${event.kind === 'delivery' ? 'delivery' : 'status'}.${value}`
  return te(key) ? t(key) : value
}
const change = (event: JourneyEvent) => {
  if (event.fromStatus || event.toStatus) return `${state(event, event.fromStatus)} → ${state(event, event.toStatus)}`
  if (event.oldDate || event.newDate) return `${event.oldDate ? date(event.oldDate) : '—'} → ${event.newDate ? date(event.newDate) : '—'}`
  return null
}
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('platformCenterJourney.history')" :description="t('platformCenterJourney.historyDescription')">
    <SharedPageState :loading="props.loading && !history.items.length" :error="props.error" :empty="!history.items.length" :empty-text="t('platformCenterJourney.empty')" @retry="emit('retry')">
      <ol class="divide-y divide-default">
        <li v-for="event in history.items" :key="event.id" class="min-w-0 py-3 first:pt-0 last:pb-0">
          <div class="flex min-w-0 flex-wrap items-start justify-between gap-x-3 gap-y-1">
            <h3 class="text-sm font-semibold text-highlighted">{{ label(event) }}</h3>
            <time :datetime="event.at" class="text-xs tabular-nums text-muted">{{ date(event.at) }}</time>
          </div>
          <p class="mt-1 text-xs text-muted">{{ t(`platformCenterJourney.sources.${event.source}`) }}<template v-if="event.reference"> · <bdi>{{ event.reference }}</bdi></template></p>
          <p class="mt-1 text-xs text-muted">{{ t('platformCenterJourney.actor') }}: <bdi>{{ event.actor?.name || t('platformCenterJourney.unknownActor') }}</bdi></p>
          <p v-if="change(event)" class="mt-1 text-sm"><bdi dir="ltr">{{ change(event) }}</bdi></p>
          <p v-if="event.detail" class="mt-1 whitespace-pre-line break-words text-sm"><bdi>{{ event.detail }}</bdi></p>
        </li>
      </ol>
    </SharedPageState>
    <SharedListFooter v-if="history.total" class="mt-3" :count-label="t('platformCenterJourney.count', { count: history.total }, history.total)" :page="page" :pages="pages" :disabled="!hydrated || props.fetching" @update:page="value => { page = value }" />
  </SharedRecordSection>
</template>
