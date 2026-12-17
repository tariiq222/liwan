<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import FxRevaluationList from '@/components/finance/currency/FxRevaluationList.vue'
import FxRevaluationPreview from '@/components/finance/currency/FxRevaluationPreview.vue'
import { FX_REVALUATIONS_PATH, fxRevaluationPath } from '@/components/finance/currency/currencyModel'

// The revaluation create panel over the runs list; a posted run opens as a record that returns to the same list.
const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()
const backTo = computed(() => safeReturnTo(route.query.returnTo, FX_REVALUATIONS_PATH, [FX_REVALUATIONS_PATH]))
const allowed = computed(() => can('finance.currency.manage'))
function saved(id: number) {
  void navigateTo({ path: fxRevaluationPath(id), query: { returnTo: backTo.value } }, { replace: true })
}
</script>

<template>
  <SharedListPage :title="t('financeCurrency.fx.title')" hide-header>
    <FxRevaluationList background />
  </SharedListPage>
  <SharedCreatePanel :title="t('financeCurrency.fx.new')" :back-to="backTo" size="wide">
    <FxRevaluationPreview v-if="allowed" :back-to="backTo" @saved="saved" />
    <SharedForbiddenState v-else :description="t('financeCurrency.forbidden')" />
  </SharedCreatePanel>
</template>
