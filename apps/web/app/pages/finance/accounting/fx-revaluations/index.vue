<script setup lang="ts">
import FxRevaluationList from '@/components/finance/currency/FxRevaluationList.vue'
import { FX_REVALUATIONS_PATH } from '@/components/finance/currency/currencyModel'

const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()
const createTo = computed(() => can('finance.currency.manage') && can('finance.entries.post')
  ? { path: `${FX_REVALUATIONS_PATH}/new`, query: { returnTo: route.fullPath } }
  : undefined)
</script>

<template>
  <SharedListPage :title="t('financeCurrency.fx.title')" :description="t('financeCurrency.fx.description')" :create-to="createTo" :create-label="t('financeCurrency.fx.new')" create-test-id="finance-fx-new">
    <FxRevaluationList :create-to="createTo" />
  </SharedListPage>
</template>
