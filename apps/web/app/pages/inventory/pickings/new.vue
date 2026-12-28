<script setup lang="ts">
import { PICKINGS_PATH, pickingPath } from '@/composables/inventory/inventoryPaths'
import { useActionModalBack } from '@/composables/inventory/useInventoryListRoute'

// The new transfer opens as a panel over the pickings list; a saved transfer opens its record, carrying the same way back.
const { t } = useI18n()
const { can } = useAccess()
const backTo = useActionModalBack(PICKINGS_PATH)
const allowed = computed(() => can('inventory.stock.manage'))
function saved(picking: { id: number }) {
  void navigateTo({ path: pickingPath(picking.id), query: { returnTo: backTo.value } }, { replace: true })
}
</script>

<template>
  <SharedListPage hide-header :title="t('inventory.pickings.title')">
    <InventoryPickingList background />
  </SharedListPage>
  <SharedActionModal :title="t('inventory.transfer.new')" :back-to="backTo">
    <InventoryTransferForm v-if="allowed" :back-to="backTo" @saved="saved" />
    <SharedForbiddenState v-else :description="t('inventory.forbiddenManage')" />
  </SharedActionModal>
</template>
