<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { InventoryLocation } from '@liwan/contracts'
import { INVENTORY_PAGE_SIZE, LOCATION_USAGES, locationActiveFilterCount, locationFiltersFromQuery, locationParams } from '@/composables/inventory/inventoryListParams'
import { LOCATIONS_PATH, locationPath } from '@/composables/inventory/inventoryPaths'
import { titleMeta } from '@/composables/inventory/inventoryTable'
import { useInventoryLocations } from '@/composables/inventory/useInventory'
import { useInventoryListRoute } from '@/composables/inventory/useInventoryListRoute'

// The stock locations. Staff create and edit internal ones; the others (suppliers, customers, inventory loss) are listed
// so the ledger's names resolve, and open read only. `background` is the list behind the create panel.
const props = defineProps<{ background?: boolean }>()
const { t } = useI18n()
const { can } = useAccess()
const allowed = computed(() => can('inventory.stock.read'))
const { hydrated, filterQuery, search, update, location } = useInventoryListRoute(LOCATIONS_PATH, () => props.background)
const filters = computed(() => locationFiltersFromQuery(filterQuery.value))
const activeCount = computed(() => locationActiveFilterCount(filters.value))
const query = useInventoryLocations(() => locationParams(filters.value), allowed)
const rows = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const recordTo = (row: InventoryLocation) => ({ path: locationPath(row.id), query: { returnTo: location.value } })
const usageItems = computed(() => [{ value: 'all', label: t('inventory.filters.allUsages') }, ...LOCATION_USAGES.map(usage => ({ value: usage, label: t(`inventory.usages.${usage}`) }))])
const clear = () => { search.value = ''; void update({ q: undefined, usage: undefined, archived: undefined, page: undefined }) }
const setUsage = (value: unknown) => void update({ usage: value === 'all' ? undefined : String(value), page: undefined })
const setArchived = (value: boolean | 'indeterminate') => void update({ archived: value === true ? 'true' : undefined, page: undefined })

const columns = computed<TableColumn<InventoryLocation>[]>(() => [
  { id: 'name', header: t('inventory.locations.columns.name'), meta: titleMeta<InventoryLocation>() },
  { id: 'usage', header: t('inventory.locations.columns.usage') },
  { id: 'warehouse', header: t('inventory.locations.columns.warehouse') },
  { id: 'status', header: t('inventory.locations.columns.status') },
])
const dash = computed(() => t('app.notAvailable'))
</script>

<template>
  <SharedForbiddenState v-if="!allowed" :description="t('inventory.forbidden')" />
  <InventoryListCard
    v-else
    v-model:search="search"
    :rows="rows" :columns="columns" row-key="id" :row-to="recordTo" :caption="t('inventory.locations.title')" :total="total" :page="filters.page" :page-size="INVENTORY_PAGE_SIZE"
    :loading="query.isPending.value" :fetching="query.isFetching.value" :error="query.error.value" :active-count="activeCount" :hydrated="hydrated"
    empty-icon="i-lucide-map-pin" :empty-title="t('inventory.locations.empty')" :search-label="t('inventory.locations.search')"
    :footer-label="t('inventory.locations.footer', { shown: rows.length, total }, total)" test-id="inventory-locations"
    @retry="query.refetch" @clear="clear" @submit="update({ q: search.trim() || undefined, page: undefined })"
    @update:page="value => update({ page: value > 1 ? String(value) : undefined })"
  >
    <template #filters>
      <SharedFilterField :label="t('inventory.filters.usage')" for="inventory-filter-usage">
        <USelect id="inventory-filter-usage" class="w-full md:w-44" :model-value="filters.usage ?? 'all'" :items="usageItems" :disabled="!hydrated" @update:model-value="setUsage" />
      </SharedFilterField>
      <SharedFilterField :label="t('inventory.filters.archived')" for="inventory-filter-archived">
        <UCheckbox id="inventory-filter-archived" :model-value="filters.archived" :label="t('inventory.filters.archivedOnly')" :disabled="!hydrated" @update:model-value="setArchived" />
      </SharedFilterField>
    </template>
    <template #name-cell="{ row }">
      <NuxtLink :to="recordTo(row.original)" class="block min-w-0 truncate font-semibold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" :title="row.original.complete_name" :data-testid="`inventory-location-row-${row.original.id}`" @click="!hydrated && $event.preventDefault()">{{ row.original.name }}</NuxtLink>
      <p class="truncate text-sm text-muted">{{ row.original.complete_name }}</p>
    </template>
    <template #usage-cell="{ row }">{{ t(`inventory.usages.${row.original.usage}`) }}</template>
    <template #warehouse-cell="{ row }">{{ row.original.warehouse?.name ?? dash }}</template>
    <template #status-cell="{ row }"><SharedStatusBadge size="sm" :tone="row.original.active ? 'success' : 'neutral'" :label="t(row.original.active ? 'inventory.locations.active' : 'inventory.locations.archived')" /></template>
  </InventoryListCard>
</template>
