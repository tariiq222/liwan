<script setup lang="ts">
import { SCRAPS_PATH } from '@/composables/inventory/inventoryPaths'
import { useInventoryListRoute } from '@/composables/inventory/useInventoryListRoute'

const { t } = useI18n()
const { can } = useAccess()
const { location } = useInventoryListRoute(SCRAPS_PATH, () => false)
</script>

<template>
  <SharedListPage :title="t('inventory.scraps.title')" :description="t('inventory.scraps.description')" :create-to="can('inventory.stock.manage') ? { path: `${SCRAPS_PATH}/new`, query: { returnTo: location } } : undefined" :create-label="t('inventory.scrapForm.new')" create-test-id="inventory-scrap-new">
    <InventoryScrapList />
  </SharedListPage>
</template>
