<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { FinanceFiscalPosition } from '@liwan/contracts'
import type { RowAction } from '@liwan/ui/app/components/shared/data/RowActions.vue'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import { h } from 'vue'
import { useArchiveFiscalPosition, useFiscalPositions } from '@/composables/finance/useFiscalPositions'
import { canArchiveFiscalPosition, canEditFiscalPosition } from './fiscalPositionForms'
import RecordArchiveConfirm from './RecordArchiveConfirm.vue'
import RecordsFilters from './RecordsFilters.vue'
import { useRecordList } from './useRecordList'

// The fiscal positions visible to the current company: search and archived filters in the URL, and a page of rows.
// Automatic localization positions stay protected (cannot be renamed or archived); manual positions are archived, never deleted.
const props = defineProps<{ background?: boolean }>()
const { t } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const route = useRoute()
const canManage = computed(() => can('finance.taxes.manage'))
const currentCompanyId = computed(() => me.value?.company.id ?? null)
const list = useRecordList<FinanceFiscalPosition>({
  fallbackPath: '/settings/apps/finance/fiscal-positions',
  background: () => props.background,
  list: params => useFiscalPositions(params),
})
const { mutateAsync: send, isPending: archiving } = useArchiveFiscalPosition()
const archivingItem = ref<FinanceFiscalPosition | null>(null)

const columns = computed<TableColumn<FinanceFiscalPosition>[]>(() => [
  { id: 'name', header: t('financeRecords.fiscalPositions.columns.name') },
  { id: 'mode', header: t('financeRecords.fiscalPositions.columns.mode') },
  { id: 'company', header: t('financeRecords.fiscalPositions.columns.company') },
  { id: 'state', header: t('financeRecords.columns.state') },
  { id: 'actions', header: () => h('span', { class: 'sr-only' }, t('app.actions')), meta: { class: { th: 'w-0', td: 'w-0 text-end' } } },
])
const dash = computed(() => t('app.notAvailable'))
const detailTo = (position: FinanceFiscalPosition) => ({
  path: `/settings/apps/finance/fiscal-positions/${position.id}`,
  query: returnToQuery(route.fullPath),
})
const modeTone = (position: FinanceFiscalPosition) => position.auto_apply ? 'primary' : 'neutral'
const modeLabel = (position: FinanceFiscalPosition) => t(`financeRecords.fiscalPositions.modes.${position.auto_apply ? 'automatic' : 'manual'}`)
const stateTone = (position: FinanceFiscalPosition) => position.active ? 'success' : 'neutral'
const stateLabel = (position: FinanceFiscalPosition) => t(`financeRecords.states.${position.active ? 'active' : 'archived'}`)

function actions(position: FinanceFiscalPosition): RowAction[] {
  const rows: RowAction[] = [
    { label: t('financeRecords.fiscalPositions.actions.view'), icon: 'i-lucide-eye', to: detailTo(position) },
  ]
  if (canEditFiscalPosition(position, currentCompanyId.value, canManage.value)) {
    rows.push({
      label: t('financeRecords.actions.edit'),
      icon: 'i-lucide-pencil',
      to: { path: `/settings/apps/finance/fiscal-positions/${position.id}/edit`, query: returnToQuery(route.fullPath) },
    })
  }
  if (canArchiveFiscalPosition(position, currentCompanyId.value, canManage.value)) {
    rows.push({
      label: t(`financeRecords.actions.${position.active ? 'archive' : 'unarchive'}`),
      icon: position.active ? 'i-lucide-archive' : 'i-lucide-archive-restore',
      destructive: position.active,
      onSelect: () => { archivingItem.value = position },
    })
  }
  return rows
}
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)">
    <RecordArchiveConfirm
      v-if="archivingItem"
      :key="archivingItem.id"
      scope="fiscalPositions"
      :name="archivingItem.name"
      :active="archivingItem.active"
      :pending="archiving"
      :send="archive => send({ id: archivingItem!.id, revision: archivingItem!.revision, archive })"
      @done="archivingItem = null"
      @cancel="archivingItem = null"
    />
    <SharedListCard data-testid="finance-record-fiscal-positions">
      <template #filters>
        <RecordsFilters
          id-prefix="finance-record-fiscal-positions"
          :filters="list.filters.value"
          :active-count="list.activeCount.value"
          :hydrated="list.hydrated.value"
          :search="list.search.value"
          :search-placeholder="t('financeRecords.fiscalPositions.search')"
          @update:search="value => { list.search.value = value }"
          @submit="list.submitSearch"
          @clear="list.clearFilters"
          @state="list.setState"
        />
      </template>
      <SharedPageState :error="list.query.error.value" :keep-content="list.items.value.length > 0" @retry="list.query.refetch">
        <SharedEmptyState
          v-if="list.showEmpty.value"
          :icon="list.activeCount.value ? 'i-lucide-filter-x' : 'i-lucide-arrow-left-right'"
          class="m-(--liwan-card-pad-dense)"
          :title="t(list.activeCount.value ? 'app.noResults' : 'financeRecords.fiscalPositions.empty')"
        />
        <div v-else class="min-w-0 [&_table]:w-full [&_table]:min-w-[max(100%,640px)]">
          <SharedDataTable
            bare
            :rows="list.items.value"
            :columns="columns"
            row-key="id"
            :loading="list.query.isPending.value"
            :caption="t('financeRecords.fiscalPositions.title')"
          >
            <template #name-cell="{ row }">
              <div class="flex items-center gap-2">
                <NuxtLink
                  :to="detailTo(row.original)"
                  class="font-semibold text-primary hover:underline"
                  :data-testid="`finance-fiscal-position-link-${row.original.id}`"
                >
                  {{ row.original.name }}
                </NuxtLink>
                <SharedStatusBadge
                  v-if="row.original.protected"
                  size="sm"
                  tone="primary"
                  :label="t('financeRecords.fiscalPositions.protectedBadge')"
                />
              </div>
            </template>
            <template #mode-cell="{ row }">
              <SharedStatusBadge size="sm" :tone="modeTone(row.original)" :label="modeLabel(row.original)" />
            </template>
            <template #company-cell="{ row }">{{ row.original.company.name || dash }}</template>
            <template #state-cell="{ row }">
              <SharedStatusBadge size="sm" :tone="stateTone(row.original)" :label="stateLabel(row.original)" />
            </template>
            <template #actions-cell="{ row }">
              <SharedRowActions
                :actions="actions(row.original)"
                :label="t('financeRecords.fiscalPositions.actionsNamed', { name: row.original.name })"
                :disabled="!list.hydrated.value || archivingItem !== null"
              />
            </template>
            <template #mobile-row="{ row }">
              <div class="flex min-w-0 items-start justify-between gap-2" :data-testid="`finance-record-fiscal-position-${row.id}`">
                <div class="flex min-w-0 flex-col gap-1">
                  <NuxtLink :to="detailTo(row)" class="truncate font-semibold text-primary hover:underline">{{ row.name }}</NuxtLink>
                  <span class="text-sm text-muted">{{ row.company.name || dash }}</span>
                  <div class="flex flex-wrap items-center gap-1.5">
                    <SharedStatusBadge size="sm" :tone="modeTone(row)" :label="modeLabel(row)" />
                    <SharedStatusBadge size="sm" :tone="stateTone(row)" :label="stateLabel(row)" />
                    <SharedStatusBadge v-if="row.protected" size="sm" tone="primary" :label="t('financeRecords.fiscalPositions.protectedBadge')" />
                  </div>
                </div>
                <SharedRowActions
                  :actions="actions(row)"
                  :label="t('financeRecords.fiscalPositions.actionsNamed', { name: row.name })"
                  :disabled="!list.hydrated.value || archivingItem !== null"
                />
              </div>
            </template>
          </SharedDataTable>
        </div>
      </SharedPageState>
      <template v-if="list.query.data.value && !list.showEmpty.value" #footer>
        <SharedListFooter
          :count-label="t('financeRecords.fiscalPositions.footer', { shown: list.items.value.length, total: list.total.value }, list.total.value)"
          :page="list.filters.value.page"
          :pages="list.pages.value"
          :disabled="!list.hydrated.value || list.query.isFetching.value"
          count-test-id="finance-record-fiscal-position-count"
          @update:page="list.setPage"
        />
      </template>
    </SharedListCard>
  </div>
</template>
