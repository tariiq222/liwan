<script setup lang="ts">
const { t } = useI18n()
</script>

<template>
  <SharedPageContainer width="list">
    <SharedPageHeader :title="t('queue.title')" />
    <SharedEmptyState bordered icon="i-lucide-layout-grid" :title="t('queue.empty')" />
  </SharedPageContainer>
</template>
