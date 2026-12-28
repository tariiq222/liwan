<script setup lang="ts">
import type { FinanceBankAutoReconcile } from '@liwan/contracts'
import { useAutoReconcileFinanceBankStatement } from '@/composables/finance/useFinanceBank'
import { financeErrorMessage } from '../financeErrors'
import { bankErrorKey } from './bankErrors'
import { autoMatchCounts } from './bankModel'

// Matches a statement's open lines that have exactly one certain item, and, when the company matches with review, proposes the
// reconciliation rules on the lines no item settles. The first press only reports what would happen; writing needs the second,
// explicit one, and a proposal is only saved for a person to confirm. Ambiguous and unmatched lines are left to a person, never guessed.
const props = defineProps<{ statementId: number }>()
const { t } = useI18n()
const hydrated = useHydrated()
const call = useAutoReconcileFinanceBankStatement()
const result = ref<FinanceBankAutoReconcile | null>(null)
const error = ref('')

async function run(apply: boolean) {
  if (!hydrated.value || call.isPending.value) return
  error.value = ''
  try {
    result.value = await call.mutateAsync({ id: props.statementId, apply })
  } catch (cause) {
    error.value = financeErrorMessage(cause, bankErrorKey, t)
  }
}
const counts = computed(() => result.value ? autoMatchCounts(result.value) : null)
const actionable = computed(() => (counts.value?.matched ?? 0) + (counts.value?.proposed ?? 0))
</script>

<template>
  <div class="grid gap-3 p-(--liwan-card-pad-dense)" data-testid="finance-bank-auto-match">
    <UAlert v-if="error" role="alert" color="error" variant="subtle" :title="error" />
    <template v-if="result">
      <UAlert
        :color="result.applied ? 'success' : 'info'"
        variant="subtle"
        :title="t(result.applied ? 'financeBank.auto.applied' : 'financeBank.auto.found', { matched: counts!.matched, review: counts!.review }, counts!.matched)"
        data-testid="finance-bank-auto-result"
      >
        <template v-if="counts!.proposed || counts!.unbalanced || counts!.failed || counts!.withholding || counts!.parentJournal" #description>
          <p v-if="counts!.proposed" data-testid="finance-bank-auto-proposed">{{ t(result.applied ? 'financeBank.auto.proposedApplied' : 'financeBank.auto.proposedFound', { count: counts!.proposed }, counts!.proposed) }}</p>
          <p v-if="counts!.unbalanced" data-testid="finance-bank-auto-unbalanced">{{ t('financeBank.auto.unbalanced', { count: counts!.unbalanced }, counts!.unbalanced) }}</p>
          <p v-if="counts!.failed" data-testid="finance-bank-auto-failed">{{ t('financeBank.auto.failed', { count: counts!.failed }, counts!.failed) }}</p>
          <p v-if="counts!.withholding" data-testid="finance-bank-auto-withholding">{{ t('financeBank.auto.withholding', { count: counts!.withholding }, counts!.withholding) }}</p>
          <p v-if="counts!.parentJournal" data-testid="finance-bank-auto-parent-journal">{{ t('financeBank.auto.parentJournal', { count: counts!.parentJournal }, counts!.parentJournal) }}</p>
        </template>
      </UAlert>
    </template>
    <div class="flex flex-wrap items-center gap-2">
      <UButton v-if="!result || result.applied" color="neutral" variant="outline" icon="i-lucide-wand-sparkles" :disabled="!hydrated" :loading="call.isPending.value" :label="t('financeBank.auto.check')" data-testid="finance-bank-auto-check" @click="run(false)" />
      <template v-else>
        <UButton color="primary" :disabled="!hydrated || !actionable" :loading="call.isPending.value" :label="t('financeBank.auto.apply', { count: actionable }, actionable)" data-testid="finance-bank-auto-apply" @click="run(true)" />
        <UButton color="neutral" variant="outline" :disabled="call.isPending.value" :label="t('app.cancel')" @click="result = null" />
      </template>
    </div>
  </div>
</template>
