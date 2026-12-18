<script setup lang="ts">
import { INVENTORY_PATH } from '@/composables/inventory/inventoryPaths'

// Stock on hand: the landing page of Inventory.
const { t } = useI18n()
const { can } = useAccess()
</script>

<template>
  <SharedListPage :title="t('inventory.stock.title')" :description="t('inventory.stock.description')" :create-to="can('inventory.stock.manage') ? { path: `${INVENTORY_PATH}/pickings/new` } : undefined" :create-label="t('inventory.transfer.new')" create-test-id="inventory-transfer-new">
    <InventoryStockList />
  </SharedListPage>
</template>
