<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { InventoryScrap } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { INVENTORY_PAGE_SIZE, locationOnlyActiveFilterCount, locationOnlyFiltersFromQuery, locationOnlyParams } from '@/composables/inventory/inventoryListParams'
import { formatQuantityWithUnit } from '@/composables/inventory/inventoryFormat'
import { SCRAPS_PATH } from '@/composables/inventory/inventoryPaths'
import { titleMeta } from '@/composables/inventory/inventoryTable'
import { useInventoryLocationChoices, useInventoryScraps } from '@/composables/inventory/useInventory'
import { useInventoryListRoute } from '@/composables/inventory/useInventoryListRoute'

// The scrapped stock: each scrap is done as it is made, so this list is a record and has no actions. `background` is the
// list behind the create panel.
const props = defineProps<{ background?: boolean }>()
const { t } = useI18n()
const { can } = useAccess()
const allowed = computed(() => can('inventory.stock.read'))
const { hydrated, filterQuery, update } = useInventoryListRoute(SCRAPS_PATH, () => props.background)
const filters = computed(() => locationOnlyFiltersFromQuery(filterQuery.value))
const activeCount = computed(() => locationOnlyActiveFilterCount(filters.value))
const query = useInventoryScraps(() => locationOnlyParams(filters.value), allowed)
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
const columns = computed<TableColumn<InventoryScrap>[]>(() => [
  { id: 'date', header: t('inventory.scraps.columns.date') },
  { id: 'name', header: t('inventory.scraps.columns.name') },
  { id: 'product', header: t('inventory.scraps.columns.product'), meta: titleMeta<InventoryScrap>() },
  { id: 'location', header: t('inventory.scraps.columns.location') },
  { id: 'quantity', header: t('inventory.scraps.columns.quantity'), meta: numeric },
  { id: 'reason', header: t('inventory.scraps.columns.reason') },
])
const dash = computed(() => t('app.notAvailable'))
</script>

<template>
  <SharedForbiddenState v-if="!allowed" :description="t('inventory.forbidden')" />
  <InventoryListCard
    v-else
    :rows="rows" :columns="columns" row-key="id" :caption="t('inventory.scraps.title')" :total="total" :page="filters.page" :page-size="INVENTORY_PAGE_SIZE"
    :loading="query.isPending.value" :fetching="query.isFetching.value" :error="query.error.value" :active-count="activeCount" :hydrated="hydrated"
    empty-icon="i-lucide-trash-2" :empty-title="t('inventory.scraps.empty')"
    :footer-label="t('inventory.scraps.footer', { shown: rows.length, total }, total)" test-id="inventory-scraps"
    @retry="query.refetch" @clear="clear"
    @update:page="value => update({ page: value > 1 ? String(value) : undefined })"
  >
    <template #filters>
      <SharedFilterField :label="t('inventory.filters.location')" for="inventory-filter-location">
        <USelect id="inventory-filter-location" class="w-full md:w-56" :model-value="filters.locationId ? String(filters.locationId) : 'all'" :items="locationItems" :disabled="!hydrated" @update:model-value="setLocation" />
      </SharedFilterField>
    </template>
    <template #date-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ formatDateTime(row.original.date) }}</bdi></template>
    <template #name-cell="{ row }"><bdi>{{ row.original.name }}</bdi></template>
    <template #product-cell="{ row }"><span class="block min-w-0 truncate font-semibold text-highlighted" :title="row.original.product.name">{{ row.original.product.name }}</span></template>
    <template #location-cell="{ row }">{{ row.original.location.name }}</template>
    <template #quantity-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ formatQuantityWithUnit(row.original.quantity, row.original.unit) }}</bdi></template>
    <template #reason-cell="{ row }">{{ row.original.reason ?? dash }}</template>
  </InventoryListCard>
</template>
