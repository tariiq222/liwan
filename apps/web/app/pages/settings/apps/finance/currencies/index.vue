<script setup lang="ts">
import CurrencyList from '@/components/finance/currency/CurrencyList.vue'

const { t } = useI18n()
</script>

<template>
  <SharedListPage :title="t('financeCurrency.title')" :description="t('financeCurrency.description')">
    <CurrencyList />
  </SharedListPage>
</template>
