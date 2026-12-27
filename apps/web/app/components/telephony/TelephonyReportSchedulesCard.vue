<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { TelephonyReportSchedule } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { useReportScheduleAccess, useReportScheduleViewAccess, useReportSchedules } from '@/composables/telephony/useReportSchedules'

const { t } = useI18n()
const route = useRoute()
const visible = useReportScheduleViewAccess()
const writable = useReportScheduleAccess()
const query = useReportSchedules(visible)
const columns = computed<TableColumn<TelephonyReportSchedule>[]>(() => [
  { accessorKey: 'name', header: t('telephony.schedules.name') },
  { accessorKey: 'frequency', header: t('telephony.schedules.frequencyLabel') },
  { accessorKey: 'time', header: t('telephony.schedules.time') },
  { accessorKey: 'queue', header: t('telephony.calls.queue') },
  { accessorKey: 'active', header: t('telephony.schedules.activation') },
  { accessorKey: 'lastStatus', header: t('telephony.schedules.lastStatus') },
  { accessorKey: 'nextRunAt', header: t('telephony.schedules.nextRun') },
])
const destination = (row: TelephonyReportSchedule) => ({ path: `/calls/report-schedules/${row.id}/edit`, query: route.query })
const nextRun = (row: TelephonyReportSchedule) => row.nextRunAt ? formatDateTime(row.nextRunAt, row.timezone) : t('telephony.schedules.noNextRun')
</script>

<template>
  <section v-if="visible" id="schedules" class="grid min-w-0 gap-2">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h2 class="text-base font-semibold text-highlighted">{{ t('telephony.schedules.title') }}</h2>
      <UButton v-if="writable" :to="{ path: '/calls/report-schedules/new', query: route.query }" icon="i-lucide-plus" :label="t('telephony.schedules.create')" />
    </div>
    <p class="text-sm text-muted">{{ t('telephony.schedules.description') }}</p>
    <SharedListCard>
      <SharedDataTable bare :rows="query.data.value?.items ?? []" :columns="columns" row-key="id" :row-to="writable ? destination : undefined" :caption="t('telephony.schedules.title')" :loading="query.isLoading.value" :error="query.error.value" :empty-text="t('telephony.schedules.empty')" empty-icon="i-lucide-calendar-clock" @retry="query.refetch()">
        <template #name-cell="{ row }">
          <NuxtLink v-if="writable" :to="destination(row.original)" class="font-medium text-highlighted hover:underline"><bdi>{{ row.original.name }}</bdi></NuxtLink>
          <bdi v-else class="font-medium text-highlighted">{{ row.original.name }}</bdi>
        </template>
        <template #frequency-cell="{ row }"><span>{{ t(`telephony.schedules.frequency.${row.original.frequency}`) }}</span><p class="text-xs text-muted">{{ t(`telephony.schedules.period.${row.original.frequency}`) }}</p></template>
        <template #time-cell="{ row }"><bdi dir="ltr">{{ row.original.time }}</bdi><p class="text-xs text-muted"><bdi>{{ row.original.timezone }}</bdi></p></template>
        <template #queue-cell="{ row }"><bdi>{{ row.original.queue?.name ?? t('telephony.calls.allQueues') }}</bdi></template>
        <template #active-cell="{ row }"><SharedStatusBadge :tone="row.original.active ? 'success' : 'neutral'" :label="t(row.original.active ? 'telephony.schedules.enabled' : 'telephony.schedules.paused')" /></template>
        <template #lastStatus-cell="{ row }">{{ t(`telephony.schedules.status.${row.original.lastStatus}`) }}</template>
        <template #nextRunAt-cell="{ row }"><bdi>{{ nextRun(row.original) }}</bdi></template>
        <template #mobile-row="{ row }">
          <div class="grid min-w-0 gap-2">
            <NuxtLink v-if="writable" :to="destination(row)" class="font-semibold text-highlighted hover:underline"><bdi>{{ row.name }}</bdi></NuxtLink>
            <bdi v-else class="font-semibold text-highlighted">{{ row.name }}</bdi>
            <dl class="grid grid-cols-2 gap-2 text-sm">
              <div><dt class="text-muted">{{ t('telephony.schedules.frequencyLabel') }}</dt><dd>{{ t(`telephony.schedules.frequency.${row.frequency}`) }}<p class="text-xs text-muted">{{ t(`telephony.schedules.period.${row.frequency}`) }}</p></dd></div>
              <div><dt class="text-muted">{{ t('telephony.schedules.time') }}</dt><dd><bdi dir="ltr">{{ row.time }}</bdi><p class="text-xs text-muted"><bdi>{{ row.timezone }}</bdi></p></dd></div>
              <div><dt class="text-muted">{{ t('telephony.calls.queue') }}</dt><dd><bdi>{{ row.queue?.name ?? t('telephony.calls.allQueues') }}</bdi></dd></div>
              <div><dt class="text-muted">{{ t('telephony.schedules.activation') }}</dt><dd>{{ t(row.active ? 'telephony.schedules.enabled' : 'telephony.schedules.paused') }}</dd></div>
              <div><dt class="text-muted">{{ t('telephony.schedules.lastStatus') }}</dt><dd>{{ t(`telephony.schedules.status.${row.lastStatus}`) }}</dd></div>
              <div><dt class="text-muted">{{ t('telephony.schedules.nextRun') }}</dt><dd><bdi>{{ nextRun(row) }}</bdi></dd></div>
            </dl>
          </div>
        </template>
      </SharedDataTable>
    </SharedListCard>
  </section>
</template>
