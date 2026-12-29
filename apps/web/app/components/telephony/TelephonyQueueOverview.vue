<script setup lang="ts">
import type { TelephonySupervision } from '@liwan/contracts'
import { queueSnapshotCounts, queueSnapshotState } from '../../composables/telephony/queueStatus'
import { callTime } from './callPresentation'

const props = defineProps<{ snapshot?: TelephonySupervision; loading: boolean; error: boolean; now: number; timeZone?: string }>()
defineEmits<{ retry: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const rows = computed(() => (props.snapshot?.items ?? []).map(row => ({
  ...row,
  visibleState: queueSnapshotState(row, props.error, props.now),
  counts: queueSnapshotCounts(row, props.error, props.now),
})))
const health = computed(() => {
  if (props.error) return 'unavailable'
  if (props.snapshot?.cellState !== 'ready') return props.snapshot?.cellState ?? 'unknown'
  return rows.value.length && rows.value.every(row => row.visibleState === 'ready') ? 'ready' : 'unknown'
})
</script>

<template>
  <SharedRecordSection :title="t('telephony.supervision.title')" :description="t('telephony.supervision.description')" data-testid="queue-overview">
    <template #actions>
      <UButton color="neutral" variant="outline" icon="i-lucide-refresh-cw" :label="t('telephony.supervision.retry')" :loading="loading" :disabled="!hydrated || loading" @click="$emit('retry')" />
    </template>
    <SharedListCard>
      <div class="grid min-w-0 gap-(--liwan-gap-card) p-(--liwan-card-pad)">
        <p class="flex flex-wrap items-center gap-2 text-sm">
          <span>{{ t('telephony.supervision.health') }}</span>
          <SharedStatusBadge :tone="health === 'ready' ? 'success' : health === 'unavailable' ? 'warning' : 'neutral'" :label="t(`telephony.supervision.healthState.${health}`)" />
        </p>
        <UAlert v-if="error" role="alert" color="warning" variant="subtle" :title="t(snapshot ? 'telephony.supervision.refreshFailed' : 'telephony.supervision.loadFailed')" />
        <div v-if="loading && !snapshot" class="flex h-28 items-center justify-center"><SharedSaduLoader /></div>
        <ul v-else-if="rows.length" class="grid min-w-0 gap-(--liwan-gap-card)">
          <SharedSubCard v-for="row in rows" :key="row.queue.id" as="li" class="grid gap-3" :data-testid="`queue-snapshot-${row.queue.id}`">
            <div class="flex min-w-0 flex-wrap items-center justify-between gap-2">
              <h3 class="min-w-0 break-words text-sm font-semibold text-highlighted"><bdi>{{ row.queue.name }}</bdi></h3>
              <SharedStatusBadge :tone="row.visibleState === 'ready' ? 'success' : 'neutral'" :label="t(`telephony.supervision.state.${row.visibleState}`)" />
            </div>
            <p v-if="row.measuredAt" class="text-xs text-muted">{{ t('telephony.supervision.measuredAt', { time: callTime(row.measuredAt, timeZone) }) }}</p>
            <template v-if="row.counts">
              <dl class="grid grid-cols-1 gap-3 text-sm sm:grid-cols-3">
                <div><dt class="text-muted">{{ t('telephony.supervision.waiting') }}</dt><dd class="font-semibold tabular-nums">{{ row.counts.waiting }}</dd></div>
                <div><dt class="text-muted">{{ t('telephony.supervision.longestWait') }}</dt><dd class="font-semibold tabular-nums">{{ t('telephony.supervision.seconds', { seconds: row.counts.longest }) }}</dd></div>
                <div><dt class="text-muted">{{ t('telephony.supervision.active') }}</dt><dd class="font-semibold tabular-nums">{{ row.counts.active }}</dd></div>
              </dl>
              <ul v-if="row.waitingSeconds?.length" class="flex flex-wrap gap-2 text-sm text-toned" :aria-label="t('telephony.supervision.waiting')">
                <li v-for="(seconds, index) in row.waitingSeconds" :key="index">{{ t('telephony.supervision.waitTime', { seconds }) }}</li>
              </ul>
              <ul v-if="row.activeCalls?.length" class="grid gap-2 text-sm" :aria-label="t('telephony.supervision.active')">
                <li v-for="(call, index) in row.activeCalls" :key="index" class="flex min-w-0 flex-wrap items-center justify-between gap-2">
                  <bdi class="min-w-0 break-words font-medium">{{ call.agent?.name || t('telephony.supervision.unknownAgent') }}</bdi>
                  <span class="text-muted">{{ call.connectedSeconds === null ? t('telephony.supervision.unknownDuration') : t('telephony.supervision.connectedTime', { seconds: call.connectedSeconds }) }}</span>
                </li>
              </ul>
              <p v-if="!row.counts.waiting && !row.counts.active" class="text-sm text-muted">{{ t('telephony.supervision.noCalls') }}</p>
            </template>
            <p v-else class="text-sm text-muted">{{ t(row.visibleState === 'warming' ? 'telephony.supervision.state.warming' : 'telephony.supervision.notCurrent') }}</p>
          </SharedSubCard>
        </ul>
        <SharedEmptyState v-else-if="!error && !loading" icon="i-lucide-list-ordered" :title="t('telephony.supervision.empty')" />
      </div>
      <template v-if="$slots.footer" #footer><slot name="footer" /></template>
    </SharedListCard>
  </SharedRecordSection>
</template>
