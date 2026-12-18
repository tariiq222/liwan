<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { InventoryWarehouse } from '@liwan/contracts'
import { titleMeta } from '@/composables/inventory/inventoryTable'
import { useInventoryWarehouses } from '@/composables/inventory/useInventory'

// The warehouses of the company: read only. The application creates, renames and archives none; its places are the
// locations under each warehouse's stock location.
const { t } = useI18n()
const { can } = useAccess()
const allowed = computed(() => can('inventory.stock.read'))
const query = useInventoryWarehouses(allowed)
const rows = computed(() => query.data.value?.items ?? [])
const showEmpty = computed(() => !query.isPending.value && !query.error.value && rows.value.length === 0)
const columns = computed<TableColumn<InventoryWarehouse>[]>(() => [
  { id: 'name', header: t('inventory.warehouses.columns.name'), meta: titleMeta<InventoryWarehouse>() },
  { id: 'code', header: t('inventory.warehouses.columns.code') },
  { id: 'stock_location', header: t('inventory.warehouses.columns.stockLocation') },
  { id: 'company', header: t('inventory.warehouses.columns.company') },
])
</script>

<template>
  <SharedForbiddenState v-if="!allowed" :description="t('inventory.forbidden')" />
  <SharedListCard v-else>
    <SharedPageState :error="query.error.value" :keep-content="rows.length > 0" @retry="query.refetch">
      <SharedEmptyState v-if="showEmpty" icon="i-lucide-warehouse" class="m-(--liwan-card-pad-dense)" :title="t('inventory.warehouses.empty')" />
      <SharedDataTable v-else bare :rows="rows" :columns="columns" row-key="id" :loading="query.isPending.value" :caption="t('inventory.warehouses.title')" data-testid="inventory-warehouses-table">
        <template #name-cell="{ row }"><span class="block min-w-0 truncate font-semibold text-highlighted" :title="row.original.name">{{ row.original.name }}</span></template>
        <template #code-cell="{ row }"><bdi>{{ row.original.code }}</bdi></template>
        <template #stock_location-cell="{ row }">{{ row.original.stock_location.name }}</template>
        <template #company-cell="{ row }">{{ row.original.company.name }}</template>
      </SharedDataTable>
    </SharedPageState>
  </SharedListCard>
</template>
