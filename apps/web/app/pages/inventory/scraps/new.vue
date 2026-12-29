<script setup lang="ts">
import { SCRAPS_PATH } from '@/composables/inventory/inventoryPaths'
import { useActionModalBack } from '@/composables/inventory/useInventoryListRoute'

// The new scrap opens as a panel over the scrap list; a saved scrap returns to the list.
const { t } = useI18n()
const { can } = useAccess()
const backTo = useActionModalBack(SCRAPS_PATH)
const allowed = computed(() => can('inventory.stock.manage'))
const saved = () => { void navigateTo(backTo.value, { replace: true }) }
</script>

<template>
  <SharedListPage hide-header :title="t('inventory.scraps.title')">
    <InventoryScrapList background />
  </SharedListPage>
  <SharedActionModal size="md" :title="t('inventory.scrapForm.new')" :back-to="backTo">
    <InventoryScrapForm v-if="allowed" :back-to="backTo" @saved="saved" />
    <SharedForbiddenState v-else :description="t('inventory.forbiddenManage')" />
  </SharedActionModal>
</template>
