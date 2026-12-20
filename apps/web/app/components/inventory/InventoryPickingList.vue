<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { InventoryPicking } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { INVENTORY_PAGE_SIZE, PICKING_KINDS, PICKING_STATES, pickingActiveFilterCount, pickingFiltersFromQuery, pickingParams } from '@/composables/inventory/inventoryListParams'
import { PICKING_STATE_TONE } from '@/composables/inventory/inventoryFormat'
import { PICKINGS_PATH, pickingPath } from '@/composables/inventory/inventoryPaths'
import { titleMeta } from '@/composables/inventory/inventoryTable'
import { useInventoryPickings } from '@/composables/inventory/useInventory'
import { useInventoryListRoute } from '@/composables/inventory/useInventoryListRoute'

// The pickings (receipts, deliveries and internal transfers). `background` is the list behind the create panel: it reads
// its filters from the panel's returnTo, and a record opened from it returns there.
const props = defineProps<{ background?: boolean }>()
const { t } = useI18n()
const { can } = useAccess()
const allowed = computed(() => can('inventory.stock.read'))
const { hydrated, filterQuery, search, update, location } = useInventoryListRoute(PICKINGS_PATH, () => props.background)
const filters = computed(() => pickingFiltersFromQuery(filterQuery.value))
const activeCount = computed(() => pickingActiveFilterCount(filters.value))
const query = useInventoryPickings(() => pickingParams(filters.value), allowed)
const rows = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const recordTo = (picking: InventoryPicking) => ({ path: pickingPath(picking.id), query: { returnTo: location.value } })
const kindItems = computed(() => [{ value: 'all', label: t('inventory.filters.allKinds') }, ...PICKING_KINDS.map(kind => ({ value: kind, label: t(`inventory.pickingKinds.${kind}`) }))])
const stateItems = computed(() => [{ value: 'all', label: t('inventory.filters.allStates') }, ...PICKING_STATES.map(state => ({ value: state, label: t(`inventory.pickingStates.${state}`) }))])
const clear = () => { search.value = ''; void update({ q: undefined, kind: undefined, state: undefined, page: undefined }) }
const setChoice = (key: 'kind' | 'state', value: unknown) => void update({ [key]: value === 'all' ? undefined : String(value), page: undefined })

const columns = computed<TableColumn<InventoryPicking>[]>(() => [
  { id: 'name', header: t('inventory.pickings.columns.name'), meta: titleMeta<InventoryPicking>() },
  { id: 'kind', header: t('inventory.pickings.columns.kind') },
  { id: 'route', header: t('inventory.pickings.columns.route') },
  { id: 'partner', header: t('inventory.pickings.columns.partner') },
  { id: 'scheduled', header: t('inventory.pickings.columns.scheduled') },
  { id: 'state', header: t('inventory.pickings.columns.state') },
])
const dash = computed(() => t('app.notAvailable'))
</script>

<template>
  <SharedForbiddenState v-if="!allowed" :description="t('inventory.forbidden')" />
  <InventoryListCard
    v-else
    v-model:search="search"
    :rows="rows" :columns="columns" row-key="id" :row-to="recordTo" :caption="t('inventory.pickings.title')" :total="total" :page="filters.page" :page-size="INVENTORY_PAGE_SIZE"
    :loading="query.isPending.value" :fetching="query.isFetching.value" :error="query.error.value" :active-count="activeCount" :hydrated="hydrated"
    empty-icon="i-lucide-truck" :empty-title="t('inventory.pickings.empty')" :search-label="t('inventory.pickings.search')"
    :footer-label="t('inventory.pickings.footer', { shown: rows.length, total }, total)" test-id="inventory-pickings"
    @retry="query.refetch" @clear="clear" @submit="update({ q: search.trim() || undefined, page: undefined })"
    @update:page="value => update({ page: value > 1 ? String(value) : undefined })"
  >
    <template #filters>
      <SharedFilterField :label="t('inventory.filters.kind')" for="inventory-filter-kind">
        <USelect id="inventory-filter-kind" class="w-full md:w-44" :model-value="filters.kind ?? 'all'" :items="kindItems" :disabled="!hydrated" @update:model-value="setChoice('kind', $event)" />
      </SharedFilterField>
      <SharedFilterField :label="t('inventory.filters.state')" for="inventory-filter-state">
        <USelect id="inventory-filter-state" class="w-full md:w-44" :model-value="filters.state ?? 'all'" :items="stateItems" :disabled="!hydrated" @update:model-value="setChoice('state', $event)" />
      </SharedFilterField>
    </template>
    <template #name-cell="{ row }">
      <NuxtLink :to="recordTo(row.original)" class="block min-w-0 whitespace-nowrap font-semibold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" :data-testid="`inventory-picking-row-${row.original.id}`" @click="!hydrated && $event.preventDefault()"><bdi>{{ row.original.name }}</bdi></NuxtLink>
      <p v-if="row.original.source" class="truncate text-sm text-muted">{{ row.original.source.name }}</p>
    </template>
    <template #kind-cell="{ row }">{{ t(`inventory.pickingKinds.${row.original.kind}`) }}</template>
    <template #route-cell="{ row }">{{ t('inventory.route', { source: row.original.source_location.name, destination: row.original.destination_location.name }) }}</template>
    <template #partner-cell="{ row }">{{ row.original.partner?.name ?? dash }}</template>
    <template #scheduled-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ row.original.scheduled_date ? formatDateTime(row.original.scheduled_date) : dash }}</bdi></template>
    <template #state-cell="{ row }"><SharedStatusBadge size="sm" :tone="PICKING_STATE_TONE[row.original.state]" :label="t(`inventory.pickingStates.${row.original.state}`)" /></template>
  </InventoryListCard>
</template>
