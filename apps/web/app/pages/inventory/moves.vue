<script setup lang="ts">
const { t } = useI18n()
</script>

<template>
  <SharedListPage :title="t('inventory.moves.title')" :description="t('inventory.moves.description')">
    <InventoryMoveList />
  </SharedListPage>
</template>
