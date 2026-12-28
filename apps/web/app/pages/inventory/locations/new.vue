<script setup lang="ts">
import { LOCATIONS_PATH, locationPath } from '@/composables/inventory/inventoryPaths'
import { useActionModalBack } from '@/composables/inventory/useInventoryListRoute'

// The new location opens as a panel over the locations list; a saved location opens its record.
const { t } = useI18n()
const { can } = useAccess()
const backTo = useActionModalBack(LOCATIONS_PATH)
const allowed = computed(() => can('inventory.stock.manage'))
function saved(location: { id: number }) {
  void navigateTo({ path: locationPath(location.id), query: { returnTo: backTo.value } }, { replace: true })
}
</script>

<template>
  <SharedListPage hide-header :title="t('inventory.locations.title')">
    <InventoryLocationList background />
  </SharedListPage>
  <SharedActionModal size="md" :title="t('inventory.locationForm.new')" :back-to="backTo">
    <InventoryLocationForm v-if="allowed" :back-to="backTo" @saved="saved" />
    <SharedForbiddenState v-else :description="t('inventory.forbiddenManage')" />
  </SharedActionModal>
</template>
