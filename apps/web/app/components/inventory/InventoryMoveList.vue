<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { InventoryMove } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { INVENTORY_PAGE_SIZE, MOVE_KINDS, MOVE_STATES, moveActiveFilterCount, moveFiltersFromQuery, moveParams } from '@/composables/inventory/inventoryListParams'
import { MOVE_STATE_TONE, formatQuantityWithUnit } from '@/composables/inventory/inventoryFormat'
import { MOVES_PATH, pickingPath } from '@/composables/inventory/inventoryPaths'
import { titleMeta } from '@/composables/inventory/inventoryTable'
import { useInventoryMoves } from '@/composables/inventory/useInventory'
import { useInventoryListRoute } from '@/composables/inventory/useInventoryListRoute'

// The move ledger: every stock move, newest first, read only. A move that belongs to a picking links to it.
const { t } = useI18n()
const { can } = useAccess()
const allowed = computed(() => can('inventory.stock.read'))
const { hydrated, filterQuery, update } = useInventoryListRoute(MOVES_PATH, () => false)
const filters = computed(() => moveFiltersFromQuery(filterQuery.value))
const activeCount = computed(() => moveActiveFilterCount(filters.value))
const query = useInventoryMoves(() => moveParams(filters.value), allowed)
const rows = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const kindItems = computed(() => [{ value: 'all', label: t('inventory.filters.allKinds') }, ...MOVE_KINDS.map(kind => ({ value: kind, label: t(`inventory.moveKinds.${kind}`) }))])
const stateItems = computed(() => [{ value: 'all', label: t('inventory.filters.allStates') }, ...MOVE_STATES.map(state => ({ value: state, label: t(`inventory.moveStates.${state}`) }))])
const clear = () => { void update({ kind: undefined, state: undefined, page: undefined }) }
const setChoice = (key: 'kind' | 'state', value: unknown) => void update({ [key]: value === 'all' ? undefined : String(value), page: undefined })

const numeric = { class: { th: 'text-end', td: 'text-end' } }
const columns = computed<TableColumn<InventoryMove>[]>(() => [
  { id: 'date', header: t('inventory.moves.columns.date') },
  { id: 'product', header: t('inventory.moves.columns.product'), meta: titleMeta<InventoryMove>() },
  { id: 'kind', header: t('inventory.moves.columns.kind') },
  { id: 'route', header: t('inventory.moves.columns.route') },
  { id: 'reference', header: t('inventory.moves.columns.reference') },
  { id: 'quantity', header: t('inventory.moves.columns.quantity'), meta: numeric },
  { id: 'state', header: t('inventory.moves.columns.state') },
])
const dash = computed(() => t('app.notAvailable'))
</script>

<template>
  <SharedForbiddenState v-if="!allowed" :description="t('inventory.forbidden')" />
  <InventoryListCard
    v-else
    :rows="rows" :columns="columns" row-key="id" :caption="t('inventory.moves.title')" :total="total" :page="filters.page" :page-size="INVENTORY_PAGE_SIZE"
    :loading="query.isPending.value" :fetching="query.isFetching.value" :error="query.error.value" :active-count="activeCount" :hydrated="hydrated"
    empty-icon="i-lucide-arrow-left-right" :empty-title="t('inventory.moves.empty')"
    :footer-label="t('inventory.moves.footer', { shown: rows.length, total }, total)" test-id="inventory-moves"
    @retry="query.refetch" @clear="clear"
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
    <template #date-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ formatDateTime(row.original.date) }}</bdi></template>
    <template #product-cell="{ row }"><span class="block min-w-0 truncate font-semibold text-highlighted" :title="row.original.product.name">{{ row.original.product.name }}</span></template>
    <template #kind-cell="{ row }">{{ t(`inventory.moveKinds.${row.original.kind}`) }}</template>
    <template #route-cell="{ row }">{{ t('inventory.route', { source: row.original.source.name, destination: row.original.destination.name }) }}</template>
    <template #reference-cell="{ row }">
      <NuxtLink v-if="row.original.picking && can('inventory.stock.read')" :to="pickingPath(row.original.picking.id)" class="font-medium hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"><bdi>{{ row.original.picking.name }}</bdi></NuxtLink>
      <bdi v-else>{{ row.original.reference ?? dash }}</bdi>
    </template>
    <template #quantity-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ formatQuantityWithUnit(row.original.quantity, row.original.unit) }}</bdi></template>
    <template #state-cell="{ row }"><SharedStatusBadge size="sm" :tone="MOVE_STATE_TONE[row.original.state]" :label="t(`inventory.moveStates.${row.original.state}`)" /></template>
  </InventoryListCard>
</template>
