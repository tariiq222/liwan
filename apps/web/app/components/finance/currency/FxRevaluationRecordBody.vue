<script setup lang="ts">
import { useCancelFxRevaluation } from '@/composables/finance/useFinanceFxRevaluations'
import FxRevaluationLines from './FxRevaluationLines.vue'
import FxRevaluationSummary from './FxRevaluationSummary.vue'
import { currencyErrorMessage, FX_REVALUATIONS_PATH } from './currencyModel'
import type { FxRevaluationRecordState } from './useFxRevaluationRecord'

// A revaluation's record: the stale warning (a backdated settlement or a changed rate; it blocks locking the period until the
// run is cancelled and run again), the cancel confirmation with its required reason, the figures and the basis lines.
const props = defineProps<{ record: FxRevaluationRecordState }>()
const { t } = useI18n()
const { can } = useAccess()
const canRerun = computed(() => can('finance.currency.manage') && can('finance.entries.post'))
const cancel = useCancelFxRevaluation()
const reason = ref('')
const attempted = ref(false)
const failure = ref('')
const reasonError = computed(() => attempted.value && !reason.value.trim() ? t('financeCurrency.fx.cancel.reasonRequired') : undefined)

async function confirmCancel() {
  const run = props.record.run
  attempted.value = true
  if (!run || !reason.value.trim()) return
  failure.value = ''
  try {
    await cancel.mutateAsync({ id: run.id, body: { revision: run.revision, reason: reason.value.trim() } })
    props.record.cancelling = false
    reason.value = ''
    attempted.value = false
  } catch (cause) {
    failure.value = currencyErrorMessage(cause, t)
  }
}
function closeCancel() {
  props.record.cancelling = false
  attempted.value = false
}
</script>

<template>
  <div v-if="record.run && record.totals" class="liwan-page-stack">
    <UAlert v-if="record.run.stale && record.run.state === 'posted'" role="status" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('financeCurrency.fx.staleTitle')" :description="t('financeCurrency.fx.staleHint')" data-testid="finance-fx-stale-alert" />
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="finance-fx-cancel-error" />
    <SharedInlineConfirm
      v-if="record.cancelling"
      :title="t('financeCurrency.fx.cancel.title', { date: record.run.date })"
      :description="t('financeCurrency.fx.cancel.hint')"
      :confirm-label="t('financeCurrency.fx.cancel.confirm')"
      :pending="cancel.isPending.value"
      @confirm="confirmCancel"
      @cancel="closeCancel"
    >
      <UFormField :label="t('financeCurrency.fx.cancel.reason')" name="finance-fx-cancel-reason" required :error="reasonError">
        <UTextarea id="finance-fx-cancel-reason" v-model="reason" class="w-full" :rows="2" maxlength="500" data-testid="finance-fx-cancel-reason" />
      </UFormField>
    </SharedInlineConfirm>
    <SharedRecordSection v-if="record.run.state === 'cancelled'" variant="tinted" :title="t('financeCurrency.fx.cancelledTitle')">
      <p class="text-sm">{{ t('financeCurrency.fx.cancelledHint') }} <NuxtLink v-if="canRerun" :to="{ path: `${FX_REVALUATIONS_PATH}/new`, query: { date: record.run.date } }" class="underline" data-testid="finance-fx-rerun">{{ t('financeCurrency.fx.rerun') }}</NuxtLink></p>
    </SharedRecordSection>
    <FxRevaluationSummary :totals="record.totals" :by-currency="record.run.by_currency" />
    <FxRevaluationLines :lines="record.run.lines" :page="record.linesPage" :loading="record.linesLoading" @update:page="record.setLinesPage" />
  </div>
</template>
