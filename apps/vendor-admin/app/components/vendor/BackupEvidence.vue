<script setup lang="ts">
import type { BackupStatus } from '@liwan/commercial-contracts'
import { formatBusinessDateTime } from '@/utils/vendorTime'

type TenantRow = BackupStatus['items'][number]
const props = defineProps<{
  section: 'scheduled' | 'watch' | 'manual' | 'drill'
  checkedAt: string
  scheduled: TenantRow['scheduled']
  drill: TenantRow['drill']
  watch: TenantRow['watch']
  manual?: TenantRow['manual']
}>()
const { t, locale } = useI18n()
const tone = computed(() => {
  const { state, outcome, daily, prune, rpo_breached } = props.scheduled
  if (state !== 'reported' || outcome === 'unknown') return 'neutral'
  if (outcome === 'failed') return 'destructive'
  if (outcome === 'held' || daily === 'owed' || daily === 'failed' || prune === 'failed' || rpo_breached) return 'warning'
  return 'info'
})
const watchTones = { fresh: 'info', stale: 'warning', unknown: 'neutral', uncovered: 'neutral' } as const
const scheduledLabel = computed(() => props.scheduled.state === 'reported'
  ? t(`vendor.backupStatus.outcome.${props.scheduled.outcome}`)
  : t(`vendor.backupStatus.state.${props.scheduled.state}`))
const number = (value: number) => new Intl.NumberFormat(locale.value === 'ar' ? 'ar-SA' : 'en', { maximumFractionDigits: 1 }).format(value)
const age = computed(() => props.scheduled.captured_at
  ? number(Math.round((Date.parse(props.checkedAt) - Date.parse(props.scheduled.captured_at)) / 60_000))
  : null)
</script>

<template>
  <div v-if="section === 'scheduled'" class="space-y-1 text-sm">
    <SharedStatusBadge :tone="tone" :label="scheduledLabel" />
    <template v-if="scheduled.state === 'reported'">
      <p v-if="scheduled.storage" class="text-muted">{{ t(`vendor.backupStatus.storage.${scheduled.storage}`) }}</p>
      <p v-if="scheduled.captured_at">{{ t('vendor.backupStatus.captureTime') }} <bdi>{{ formatBusinessDateTime(scheduled.captured_at) }}</bdi></p>
      <p v-else class="text-muted">{{ t('vendor.backupStatus.noCaptureTime') }}</p>
      <p v-if="age" class="text-muted">{{ t('vendor.backupStatus.ageMinutes', { minutes: age }) }}</p>
      <p>{{ t(`vendor.backupStatus.daily.${scheduled.daily}`) }}</p>
      <p v-if="scheduled.prune !== 'ok'" :class="scheduled.prune === 'failed' ? 'text-error' : 'text-muted'">{{ t(`vendor.backupStatus.prune.${scheduled.prune}`) }}</p>
      <p v-if="scheduled.storage === 'offsite'" :class="scheduled.rpo_breached ? 'text-error' : 'text-muted'">
        {{ t(`vendor.backupStatus.rpo.${scheduled.rpo_breached === null ? 'unknown' : scheduled.rpo_breached ? 'breached' : 'within'}`) }}
      </p>
    </template>
    <p v-if="scheduled.reported_at" class="text-muted">{{ t('vendor.backupStatus.reportTime') }} <bdi>{{ formatBusinessDateTime(scheduled.reported_at) }}</bdi></p>
  </div>
  <div v-else-if="section === 'watch'" class="space-y-1 text-sm">
    <template v-if="watch">
      <SharedStatusBadge :tone="watchTones[watch.status]" :label="t(`vendor.backupStatus.watchState.${watch.status}`)" />
      <p class="text-muted"><bdi>{{ formatBusinessDateTime(watch.checked_at) }}</bdi></p>
    </template>
    <p v-else class="text-muted">{{ t('vendor.backupStatus.noWatch') }}</p>
  </div>
  <div v-else-if="section === 'manual'" class="space-y-1 text-sm">
    <template v-if="manual">
      <p>{{ t('vendor.backupStatus.manualLocal') }}</p>
      <p class="text-muted"><bdi>{{ formatBusinessDateTime(manual.created_at) }}</bdi></p>
    </template>
    <p v-else class="text-muted">{{ manual === undefined ? t('app.notAvailable') : t('vendor.backupStatus.noManual') }}</p>
  </div>
  <div v-else class="space-y-1 text-sm">
    <template v-if="drill">
      <SharedStatusBadge
        :tone="drill.verified ? 'success' : 'destructive'"
        :label="t(drill.verified ? 'vendor.backupStatus.drillVerified' : 'vendor.backupStatus.drillFailed')"
      />
      <p><bdi>{{ formatBusinessDateTime(drill.finished_at) }}</bdi></p>
      <p v-if="drill.captured_at" class="text-muted">{{ t('vendor.backupStatus.drillCapture') }} <bdi>{{ formatBusinessDateTime(drill.captured_at) }}</bdi></p>
      <p class="text-muted">
        {{ drill.elapsed_seconds === null ? t('vendor.backupStatus.unknownDuration') : t('vendor.backupStatus.drillDuration', { seconds: number(drill.elapsed_seconds) }) }}
      </p>
    </template>
    <p v-else class="text-muted">{{ t('vendor.backupStatus.noDrill') }}</p>
  </div>
</template>
