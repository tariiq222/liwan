<script setup lang="ts">
import { ADJUSTMENTS_PATH } from '@/composables/inventory/inventoryPaths'
import { useCreatePanelBack } from '@/composables/inventory/useInventoryListRoute'

// The new count opens as a panel over the counts list; a saved count returns to the list, which shows its lines.
const { t } = useI18n()
const { can } = useAccess()
const backTo = useCreatePanelBack(ADJUSTMENTS_PATH)
const allowed = computed(() => can('inventory.stock.manage'))
const saved = () => { void navigateTo(backTo.value, { replace: true }) }
</script>

<template>
  <SharedListPage hide-header :title="t('inventory.adjustments.title')">
    <InventoryAdjustmentList background />
  </SharedListPage>
  <SharedCreatePanel :title="t('inventory.count.new')" :back-to="backTo">
    <InventoryCountForm v-if="allowed" :back-to="backTo" @saved="saved" />
    <SharedForbiddenState v-else :description="t('inventory.forbiddenManage')" />
  </SharedCreatePanel>
</template>
