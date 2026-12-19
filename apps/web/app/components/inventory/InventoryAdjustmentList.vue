<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { InventoryAdjustment } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { INVENTORY_PAGE_SIZE, locationOnlyActiveFilterCount, locationOnlyFiltersFromQuery, locationOnlyParams } from '@/composables/inventory/inventoryListParams'
import { formatQuantityWithUnit } from '@/composables/inventory/inventoryFormat'
import { ADJUSTMENTS_PATH } from '@/composables/inventory/inventoryPaths'
import { titleMeta } from '@/composables/inventory/inventoryTable'
import { useInventoryLocationChoices, useInventoryAdjustments } from '@/composables/inventory/useInventory'
import { useInventoryListRoute } from '@/composables/inventory/useInventoryListRoute'

// The stock counts that were applied: what the system held, what was counted and the difference. `background` is the
// list behind the create panel.
const props = defineProps<{ background?: boolean }>()
const { t } = useI18n()
const { can } = useAccess()
const allowed = computed(() => can('inventory.stock.read'))
const { hydrated, filterQuery, update } = useInventoryListRoute(ADJUSTMENTS_PATH, () => props.background)
const filters = computed(() => locationOnlyFiltersFromQuery(filterQuery.value))
const activeCount = computed(() => locationOnlyActiveFilterCount(filters.value))
const query = useInventoryAdjustments(() => locationOnlyParams(filters.value), allowed)
const rows = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const locations = useInventoryLocationChoices(allowed)
const locationItems = computed(() => [
  { value: 'all', label: t('inventory.filters.allLocations') },
  ...(locations.data.value?.items ?? []).map(location => ({ value: String(location.id), label: location.complete_name })),
])
const clear = () => { void update({ location_id: undefined, page: undefined }) }
const setLocation = (value: unknown) => void update({ location_id: value === 'all' ? undefined : String(value), page: undefined })

const numeric = { class: { th: 'text-end', td: 'text-end' } }
const columns = computed<TableColumn<InventoryAdjustment>[]>(() => [
  { id: 'date', header: t('inventory.adjustments.columns.date') },
  { id: 'product', header: t('inventory.adjustments.columns.product'), meta: titleMeta<InventoryAdjustment>() },
  { id: 'location', header: t('inventory.adjustments.columns.location') },
  { id: 'previous', header: t('inventory.adjustments.columns.previous'), meta: numeric },
  { id: 'counted', header: t('inventory.adjustments.columns.counted'), meta: numeric },
  { id: 'difference', header: t('inventory.adjustments.columns.difference'), meta: numeric },
])
</script>

<template>
  <SharedForbiddenState v-if="!allowed" :description="t('inventory.forbidden')" />
  <InventoryListCard
    v-else
    :rows="rows" :columns="columns" row-key="id" :caption="t('inventory.adjustments.title')" :total="total" :page="filters.page" :page-size="INVENTORY_PAGE_SIZE"
    :loading="query.isPending.value" :fetching="query.isFetching.value" :error="query.error.value" :active-count="activeCount" :hydrated="hydrated"
    empty-icon="i-lucide-clipboard-check" :empty-title="t('inventory.adjustments.empty')"
    :footer-label="t('inventory.adjustments.footer', { shown: rows.length, total }, total)" test-id="inventory-adjustments"
    @retry="query.refetch" @clear="clear"
    @update:page="value => update({ page: value > 1 ? String(value) : undefined })"
  >
    <template #filters>
      <SharedFilterField :label="t('inventory.filters.location')" for="inventory-filter-location">
        <USelect id="inventory-filter-location" class="w-full md:w-56" :model-value="filters.locationId ? String(filters.locationId) : 'all'" :items="locationItems" :disabled="!hydrated" @update:model-value="setLocation" />
      </SharedFilterField>
    </template>
    <template #date-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ formatDateTime(row.original.date) }}</bdi></template>
    <template #product-cell="{ row }"><span class="block min-w-0 truncate font-semibold text-highlighted" :title="row.original.product.name">{{ row.original.product.name }}</span></template>
    <template #location-cell="{ row }">{{ row.original.location.name }}</template>
    <template #previous-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ formatQuantityWithUnit(row.original.previous, row.original.unit) }}</bdi></template>
    <template #counted-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ formatQuantityWithUnit(row.original.counted, row.original.unit) }}</bdi></template>
    <template #difference-cell="{ row }">
      <bdi dir="ltr" class="tabular-nums" :class="row.original.difference < 0 ? 'text-error' : row.original.difference > 0 ? 'text-success' : 'text-muted'">{{ row.original.difference > 0 ? '+' : '' }}{{ formatQuantityWithUnit(row.original.difference, row.original.unit) }}</bdi>
    </template>
  </InventoryListCard>
</template>
