<script setup lang="ts">
const { t } = useI18n()
</script>

<template>
  <SharedListPage :title="t('inventory.warehouses.title')" :description="t('inventory.warehouses.description')">
    <InventoryWarehouseList />
  </SharedListPage>
</template>
