<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { TelephonyQueueMetrics } from '@liwan/contracts'

export type ReportRow = TelephonyQueueMetrics & { key: string; name: string }
defineProps<{ rows: ReportRow[]; title: string }>()
const { t, n } = useI18n()
const fields = ['total', 'answered', 'abandoned', 'other', 'averageWaitSeconds', 'averageTalkSeconds', 'recordingsAvailable'] as const
const columns = computed<TableColumn<ReportRow>[]>(() => [
  { accessorKey: 'name', header: t('telephony.reports.name'), meta: { title: true, class: { th: 'text-start', td: 'font-medium' } } },
  ...fields.map(accessorKey => ({ accessorKey, header: t(`telephony.reports.${accessorKey}`), meta: { class: { th: 'text-end', td: 'text-end tabular-nums' } } })),
])
const figure = (value: number | null) => value === null ? t('telephony.reports.unavailable') : n(value, { numberingSystem: 'latn', maximumFractionDigits: 1 })
</script>

<template>
  <section class="grid min-w-0 gap-2">
    <h2 class="text-base font-semibold text-highlighted">{{ title }}</h2>
    <SharedListCard>
    <SharedDataTable bare :rows="rows" :columns="columns" row-key="key" :caption="title" :empty-text="t('telephony.reports.empty')" empty-icon="i-lucide-chart-column">
      <template #name-cell="{ row }"><bdi>{{ row.original.name }}</bdi></template>
      <template v-for="field in fields" #[`${field}-cell`]="{ row }" :key="field"><bdi dir="ltr">{{ figure(row.original[field]) }}</bdi><span v-if="field === 'averageWaitSeconds' || field === 'averageTalkSeconds'" class="block text-xs text-muted">{{ t('telephony.reports.denominator', { count: field === 'averageWaitSeconds' ? row.original.waitCount : row.original.talkCount }) }}</span></template>
      <template #mobile-row="{ row }">
        <div class="grid min-w-0 gap-2">
          <bdi class="font-semibold text-highlighted">{{ row.name }}</bdi>
          <dl class="grid grid-cols-2 gap-2 text-sm">
            <div v-for="field in fields" :key="field" class="min-w-0">
              <dt class="text-muted">{{ t(`telephony.reports.${field}`) }}</dt>
              <dd class="tabular-nums"><bdi dir="ltr">{{ figure(row[field]) }}</bdi><span v-if="field === 'averageWaitSeconds' || field === 'averageTalkSeconds'" class="block text-xs text-muted">{{ t('telephony.reports.denominator', { count: field === 'averageWaitSeconds' ? row.waitCount : row.talkCount }) }}</span></dd>
            </div>
          </dl>
        </div>
      </template>
    </SharedDataTable>
    </SharedListCard>
  </section>
</template>
