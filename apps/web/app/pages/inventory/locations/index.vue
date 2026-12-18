<script setup lang="ts">
import { LOCATIONS_PATH } from '@/composables/inventory/inventoryPaths'
import { useInventoryListRoute } from '@/composables/inventory/useInventoryListRoute'

const { t } = useI18n()
const { can } = useAccess()
const { location } = useInventoryListRoute(LOCATIONS_PATH, () => false)
</script>

<template>
  <SharedListPage :title="t('inventory.locations.title')" :description="t('inventory.locations.description')" :create-to="can('inventory.stock.manage') ? { path: `${LOCATIONS_PATH}/new`, query: { returnTo: location } } : undefined" :create-label="t('inventory.locationForm.new')" create-test-id="inventory-location-new">
    <InventoryLocationList />
  </SharedListPage>
</template>
