<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { InventoryStockRow } from '@liwan/contracts'
import { INVENTORY_PAGE_SIZE, stockActiveFilterCount, stockFiltersFromQuery, stockParams } from '@/composables/inventory/inventoryListParams'
import { formatQuantity } from '@/composables/inventory/inventoryFormat'
import { INVENTORY_PATH } from '@/composables/inventory/inventoryPaths'
import { titleMeta } from '@/composables/inventory/inventoryTable'
import { useInventoryLocationChoices, useInventoryStock } from '@/composables/inventory/useInventory'
import { useInventoryListRoute } from '@/composables/inventory/useInventoryListRoute'

// Stock on hand: one row per product and internal location. A row below zero carries a «negative» badge. Filters live in the URL.
const { t } = useI18n()
const { can } = useAccess()
const allowed = computed(() => can('inventory.stock.read'))
const { hydrated, filterQuery, search, update } = useInventoryListRoute(INVENTORY_PATH, () => false)
const filters = computed(() => stockFiltersFromQuery(filterQuery.value))
const activeCount = computed(() => stockActiveFilterCount(filters.value))
const query = useInventoryStock(() => stockParams(filters.value), allowed)
const locations = useInventoryLocationChoices(allowed)
const rows = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const locationItems = computed(() => [
  { value: 'all', label: t('inventory.filters.allLocations') },
  ...(locations.data.value?.items ?? []).map(location => ({ value: String(location.id), label: location.complete_name })),
])
const clear = () => { search.value = ''; void update({ q: undefined, location_id: undefined, negative: undefined, page: undefined }) }
const setLocation = (value: unknown) => void update({ location_id: value === 'all' ? undefined : String(value), page: undefined })
const setNegative = (value: boolean | 'indeterminate') => void update({ negative: value === true ? 'true' : undefined, page: undefined })

const numeric = { class: { th: 'text-end', td: 'text-end' } }
const columns = computed<TableColumn<InventoryStockRow>[]>(() => [
  { id: 'product', header: t('inventory.stock.columns.product'), meta: titleMeta<InventoryStockRow>() },
  { id: 'location', header: t('inventory.stock.columns.location') },
  { id: 'warehouse', header: t('inventory.stock.columns.warehouse') },
  { id: 'quantity', header: t('inventory.stock.columns.quantity'), meta: numeric },
  { id: 'reserved', header: t('inventory.stock.columns.reserved'), meta: numeric },
  { id: 'available', header: t('inventory.stock.columns.available'), meta: numeric },
])
const dash = computed(() => t('app.notAvailable'))
const rowKey = (row: InventoryStockRow) => `${row.product.id}-${row.location.id}`
</script>

<template>
  <SharedForbiddenState v-if="!allowed" :description="t('inventory.forbidden')" />
  <InventoryListCard
    v-else
    v-model:search="search"
    :rows="rows" :columns="columns" :row-key="rowKey" :caption="t('inventory.stock.title')" :total="total" :page="filters.page" :page-size="INVENTORY_PAGE_SIZE"
    :loading="query.isPending.value" :fetching="query.isFetching.value" :error="query.error.value" :active-count="activeCount" :hydrated="hydrated"
    empty-icon="i-lucide-boxes" :empty-title="t('inventory.stock.empty')" :search-label="t('inventory.stock.search')"
    :footer-label="t('inventory.stock.footer', { shown: rows.length, total }, total)" test-id="inventory-stock"
    @retry="query.refetch" @clear="clear" @submit="update({ q: search.trim() || undefined, page: undefined })"
    @update:page="value => update({ page: value > 1 ? String(value) : undefined })"
  >
    <template #filters>
      <SharedFilterField :label="t('inventory.filters.location')" for="inventory-filter-location">
        <USelect id="inventory-filter-location" class="w-full md:w-56" :model-value="filters.locationId ? String(filters.locationId) : 'all'" :items="locationItems" :disabled="!hydrated" @update:model-value="setLocation" />
      </SharedFilterField>
      <SharedFilterField :label="t('inventory.filters.negative')" for="inventory-filter-negative">
        <UCheckbox id="inventory-filter-negative" :model-value="filters.negative" :label="t('inventory.filters.negativeOnly')" :disabled="!hydrated" @update:model-value="setNegative" />
      </SharedFilterField>
    </template>
    <template #product-cell="{ row }">
      <span class="block min-w-0 truncate font-semibold text-highlighted" :title="row.original.product.name" :data-testid="`inventory-stock-row-${row.original.product.id}-${row.original.location.id}`">{{ row.original.product.name }}</span>
    </template>
    <template #location-cell="{ row }">{{ row.original.location.name }}</template>
    <template #warehouse-cell="{ row }">{{ row.original.warehouse?.name ?? dash }}</template>
    <template #quantity-cell="{ row }">
      <span class="inline-flex items-center justify-end gap-2">
        <SharedStatusBadge v-if="row.original.negative" size="sm" tone="destructive" :label="t('inventory.stock.negative')" />
        <bdi dir="ltr" class="tabular-nums" :class="{ 'text-error': row.original.negative }">{{ formatQuantity(row.original.quantity) }}</bdi>
        <span v-if="row.original.unit" class="text-xs text-muted">{{ row.original.unit }}</span>
      </span>
    </template>
    <template #reserved-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ formatQuantity(row.original.reserved) }}</bdi></template>
    <template #available-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ formatQuantity(row.original.available) }}</bdi></template>
  </InventoryListCard>
</template>
