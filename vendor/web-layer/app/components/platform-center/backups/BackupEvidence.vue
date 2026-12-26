<script setup lang="ts">
import { BUSINESS_TIME_ZONE } from '@liwan/commercial-contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { scheduledTone, snapshotAgeMinutes, WATCH_TONES, type BackupRow } from './backupView'

const props = defineProps<{ section: 'scheduled' | 'watch' | 'manual' | 'drill'; row: BackupRow; checkedAt: string }>()
const { t } = useI18n()
const scheduled = computed(() => props.row.scheduled)
const scheduledLabel = computed(() => scheduled.value.state === 'reported'
  ? t(`platformCenterBackups.outcome.${scheduled.value.outcome}`)
  : t(`platformCenterBackups.state.${scheduled.value.state}`))
const age = computed(() => snapshotAgeMinutes(scheduled.value.captured_at, props.checkedAt))
const rpo = computed(() => scheduled.value.rpo_breached === null ? 'unknown' : scheduled.value.rpo_breached ? 'breached' : 'within')
const at = (value: string) => formatDateTime(value, BUSINESS_TIME_ZONE)
</script>

<template>
  <div v-if="section === 'scheduled'" class="space-y-1 text-sm">
    <SharedStatusBadge :tone="scheduledTone(scheduled)" :label="scheduledLabel" />
    <template v-if="scheduled.state === 'reported'">
      <p v-if="scheduled.storage" class="text-muted">{{ t(`platformCenterBackups.storage.${scheduled.storage}`) }}</p>
      <p v-if="scheduled.captured_at">{{ t('platformCenterBackups.captureTime') }} <bdi>{{ at(scheduled.captured_at) }}</bdi></p>
      <p v-else class="text-muted">{{ t('platformCenterBackups.noCaptureTime') }}</p>
      <p v-if="age !== null" class="text-muted">{{ t('platformCenterBackups.ageMinutes', { minutes: age }) }}</p>
      <p>{{ t(`platformCenterBackups.daily.${scheduled.daily}`) }}</p>
      <p v-if="scheduled.prune !== 'ok'" :class="scheduled.prune === 'failed' ? 'text-error' : 'text-muted'">{{ t(`platformCenterBackups.prune.${scheduled.prune}`) }}</p>
      <p v-if="scheduled.storage === 'offsite'" :class="scheduled.rpo_breached ? 'text-error' : 'text-muted'">{{ t(`platformCenterBackups.rpo.${rpo}`) }}</p>
    </template>
    <p v-if="scheduled.reported_at" class="text-muted">{{ t('platformCenterBackups.reportTime') }} <bdi>{{ at(scheduled.reported_at) }}</bdi></p>
  </div>
  <div v-else-if="section === 'watch'" class="space-y-1 text-sm">
    <template v-if="row.watch">
      <SharedStatusBadge :tone="WATCH_TONES[row.watch.status]" :label="t(`platformCenterBackups.watchState.${row.watch.status}`)" />
      <p class="text-muted"><bdi>{{ at(row.watch.checked_at) }}</bdi></p>
    </template>
    <p v-else class="text-muted">{{ t('platformCenterBackups.noWatch') }}</p>
  </div>
  <div v-else-if="section === 'manual'" class="space-y-1 text-sm">
    <template v-if="row.manual">
      <p>{{ t('platformCenterBackups.manualLocal') }}</p>
      <p class="text-muted"><bdi>{{ at(row.manual.created_at) }}</bdi></p>
    </template>
    <p v-else class="text-muted">{{ row.manual === undefined ? t('platformCenterBackups.notAvailable') : t('platformCenterBackups.noManual') }}</p>
  </div>
  <div v-else class="space-y-1 text-sm">
    <template v-if="row.drill">
      <SharedStatusBadge
        :tone="row.drill.verified ? 'success' : 'destructive'"
        :label="t(row.drill.verified ? 'platformCenterBackups.drillVerified' : 'platformCenterBackups.drillFailed')"
      />
      <p><bdi>{{ at(row.drill.finished_at) }}</bdi></p>
      <p v-if="row.drill.captured_at" class="text-muted">{{ t('platformCenterBackups.drillCapture') }} <bdi>{{ at(row.drill.captured_at) }}</bdi></p>
      <p class="text-muted">
        {{ row.drill.elapsed_seconds === null ? t('platformCenterBackups.unknownDuration') : t('platformCenterBackups.drillDuration', { seconds: Math.round(row.drill.elapsed_seconds) }) }}
      </p>
    </template>
    <p v-else class="text-muted">{{ t('platformCenterBackups.noDrill') }}</p>
  </div>
</template>
