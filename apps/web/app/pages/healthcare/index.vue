<script setup lang="ts">
const { t } = useI18n()
</script>

<template>
  <SharedPageContainer width="list">
    <SharedPageHeader :title="t('healthcare.title')" />
    <SharedEmptyState bordered icon="i-lucide-stethoscope" :title="t('healthcare.empty')" :description="t('healthcare.emptyHint')" />
  </SharedPageContainer>
</template>
