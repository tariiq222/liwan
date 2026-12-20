<script setup lang="ts">
import { ADJUSTMENTS_PATH } from '@/composables/inventory/inventoryPaths'
import { useInventoryListRoute } from '@/composables/inventory/useInventoryListRoute'

const { t } = useI18n()
const { can } = useAccess()
const { location } = useInventoryListRoute(ADJUSTMENTS_PATH, () => false)
</script>

<template>
  <SharedListPage :title="t('inventory.adjustments.title')" :description="t('inventory.adjustments.description')" :create-to="can('inventory.stock.manage') ? { path: `${ADJUSTMENTS_PATH}/new`, query: { returnTo: location } } : undefined" :create-label="t('inventory.count.new')" create-test-id="inventory-count-new">
    <InventoryAdjustmentList />
  </SharedListPage>
</template>
