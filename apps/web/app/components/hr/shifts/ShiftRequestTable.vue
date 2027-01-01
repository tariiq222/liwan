<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { HrShiftRequest } from '@/composables/useHrShiftRequests'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import { hrShiftRequestTone } from '@/utils/hrShiftRequestTone'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'

// The shift change requests of /hr/shifts/requests. A row opens the request's own page, where it is decided.
const props = defineProps<{
  requests: HrShiftRequest[]
  caption: string
  loading?: boolean
  error?: unknown
}>()
const emit = defineEmits<{ retry: [] }>()
const route = useRoute()
const { t } = useI18n()
const period = useHrShiftPeriod()

const columns = computed<TableColumn<HrShiftRequest>[]>(() => [
  { accessorKey: 'employee', header: t('hrShifts.requests.employee'), meta: { class: { td: 'font-semibold text-highlighted' } } },
  { accessorKey: 'requested_by', header: t('hrShifts.requests.requestedBy') },
  { accessorKey: 'date_start', header: t('hrShifts.requests.period') },
  { accessorKey: 'note', header: t('hrShifts.requests.note') },
  { accessorKey: 'state', header: t('hrShifts.columns.state') },
  { accessorKey: 'decided_by', header: t('hrShifts.requests.decidedBy') },
  { accessorKey: 'decided_at', header: t('hrShifts.requests.decidedAt') },
])

function requestTo(request: HrShiftRequest) {
  return { path: `/hr/shifts/requests/${request.id}`, query: returnToQuery(route.fullPath) }
}
</script>

<template>
  <SharedEmptyState
    v-if="!props.requests.length && !props.loading && !props.error"
    icon="i-lucide-inbox"
    class="m-(--liwan-card-pad-dense)"
    :title="t('hrShifts.requests.empty')"
    :description="t('hrShifts.requests.emptyHint')"
  />
  <SharedDataTable
    v-else
    bare
    :rows="props.requests"
    :columns="columns"
    row-key="id"
    :row-to="requestTo"
    :loading="props.loading"
    :error="props.error"
    :caption="props.caption"
    @retry="emit('retry')"
  >
    <template #employee-cell="{ row }">
      <NuxtLink :to="requestTo(row.original)" class="hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary">{{ row.original.employee.name }}</NuxtLink>
    </template>
    <template #requested_by-cell="{ row }">{{ row.original.requested_by.name }}</template>
    <template #date_start-cell="{ row }"><bdi class="tabular-nums">{{ period(row.original) }}</bdi></template>
    <template #note-cell="{ row }"><span class="line-clamp-2">{{ row.original.note }}</span></template>
    <template #state-cell="{ row }">
      <SharedStatusBadge size="sm" :tone="hrShiftRequestTone(row.original.state)" :label="t(`hrShifts.requests.state.${row.original.state}`)" />
    </template>
    <template #decided_by-cell="{ row }">{{ row.original.decided_by?.name ?? '—' }}</template>
    <template #decided_at-cell="{ row }"><span class="tabular-nums">{{ formatDateTime(row.original.decided_at) || '—' }}</span></template>
    <template #mobile-row="{ row }">
      <p class="font-semibold text-highlighted">{{ row.employee.name }}</p>
      <p class="mt-1 line-clamp-2 text-sm">{{ row.note }}</p>
      <bdi class="block text-xs text-muted tabular-nums">{{ period(row) }}</bdi>
      <p v-if="row.decided_by" class="mt-1 text-xs text-muted">{{ t('hrShifts.requests.decidedBy') }}: {{ row.decided_by.name }}</p>
      <p v-if="row.decided_at" class="text-xs text-muted tabular-nums">{{ t('hrShifts.requests.decidedAt') }}: {{ formatDateTime(row.decided_at) }}</p>
      <div class="mt-2">
        <SharedStatusBadge size="sm" :tone="hrShiftRequestTone(row.state)" :label="t(`hrShifts.requests.state.${row.state}`)" />
      </div>
    </template>
  </SharedDataTable>
</template>
