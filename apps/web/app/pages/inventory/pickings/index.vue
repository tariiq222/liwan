<script setup lang="ts">
import { PICKINGS_PATH } from '@/composables/inventory/inventoryPaths'
import { useInventoryListRoute } from '@/composables/inventory/useInventoryListRoute'

const { t } = useI18n()
const { can } = useAccess()
const { location } = useInventoryListRoute(PICKINGS_PATH, () => false)
</script>

<template>
  <SharedListPage :title="t('inventory.pickings.title')" :description="t('inventory.pickings.description')" :create-to="can('inventory.stock.manage') ? { path: `${PICKINGS_PATH}/new`, query: { returnTo: location } } : undefined" :create-label="t('inventory.transfer.new')" create-test-id="inventory-transfer-new">
    <InventoryPickingList />
  </SharedListPage>
</template>
