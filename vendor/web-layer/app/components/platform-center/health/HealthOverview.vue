<script setup lang="ts">
import { BUSINESS_TIME_ZONE } from '@liwan/commercial-contracts'
import { platformHealthSchema } from '@liwan/commercial-contracts/platform/read'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { usePlatformCenterApi } from '../../../composables/usePlatformCenterApi'
import { healthCounters, healthRows } from './healthRows'

const props = defineProps<{ canOpenLists: boolean }>()
const { t } = useI18n()
const { data, error, status, refresh } = usePlatformCenterApi('/health', platformHealthSchema, { lazy: true })
const counters = computed(() => data.value ? healthCounters(data.value.counters, props.canOpenLists) : [])
const rows = computed(() => healthRows(data.value?.components ?? [], new Date()))
const lastCheckAt = computed(() => data.value?.counters.last_health_at)
</script>

<template>
  <SharedPageState :loading="status === 'pending' && !data" :error="error" @retry="refresh">
    <div v-if="data" class="space-y-(--liwan-gap-section)">
      <section class="liwan-kpi-grid" :aria-label="t('states.metrics')">
        <SharedMetricTile
          v-for="counter in counters"
          :key="counter.id"
          density="compact"
          :icon="counter.icon"
          :tone="counter.tone"
          :label="t(`platformCenterHealth.counters.${counter.id}`)"
          :value="counter.value"
          :to="counter.to"
          value-dir="ltr"
        />
      </section>
      <SharedRecordSection variant="list" :title="t('platformCenterHealth.services.title')" :description="t('platformCenterHealth.services.hint')">
        <div
          v-for="row in rows"
          :key="row.component"
          class="flex flex-wrap items-center justify-between gap-3 px-(--liwan-card-pad) py-3"
          :data-testid="`health-${row.component}`"
          :data-state="row.state"
        >
          <div class="min-w-0">
            <p class="text-sm font-medium text-highlighted">{{ t(`platformCenterHealth.components.${row.component}`) }}</p>
            <p v-if="row.lastBeat" class="text-sm text-muted">{{ t(`platformCenterHealth.ago.${row.lastBeat.unit}`, { count: row.lastBeat.count }, row.lastBeat.count) }}</p>
            <p v-if="row.code" class="text-xs text-muted"><bdi dir="ltr">{{ row.code }}</bdi></p>
            <p v-if="row.failedJobs.length" class="text-xs text-muted">{{ t('platformCenterHealth.failedJobs', { jobs: row.failedJobs.join(', ') }) }}</p>
          </div>
          <SharedStatusBadge :tone="row.tone" :icon="row.icon" :label="t(`platformCenterHealth.states.${row.state}`)" />
        </div>
        <p v-if="lastCheckAt" class="px-(--liwan-card-pad) py-3 text-sm text-muted">
          {{ t('platformCenterHealth.services.lastWorkspaceCheck') }}: <time :datetime="lastCheckAt">{{ formatDateTime(lastCheckAt, BUSINESS_TIME_ZONE) }}</time>
        </p>
      </SharedRecordSection>
    </div>
  </SharedPageState>
</template>
