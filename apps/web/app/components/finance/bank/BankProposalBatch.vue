<script setup lang="ts">
import type { BankProposalDecisions } from './useBankProposals'

// The statement-wide decision on the pending rule proposals: confirm every one that can be confirmed, after an inline
// question. The lines that were refused stay pending and are listed with the reason of each.
const props = defineProps<{ decisions: BankProposalDecisions }>()
const { t } = useI18n()
const visible = computed(() => !!props.decisions.error || props.decisions.confirmedCount !== null || props.decisions.failures.length > 0 || props.decisions.confirmingAll || props.decisions.proposals.length >= 2)
</script>

<template>
  <div v-if="visible" class="grid gap-3 p-(--liwan-card-pad-dense)" data-testid="finance-bank-proposal-batch">
    <UAlert v-if="decisions.error" role="alert" color="error" variant="subtle" :title="decisions.error" />
    <UAlert v-if="decisions.confirmedCount !== null" color="success" variant="subtle" :title="t('financeBank.proposal.batch.done', { count: decisions.confirmedCount }, decisions.confirmedCount)" data-testid="finance-bank-proposal-batch-done" />
    <UAlert v-if="decisions.failures.length" role="alert" color="warning" variant="subtle" :title="t('financeBank.proposal.batch.failedTitle', { count: decisions.failures.length }, decisions.failures.length)" data-testid="finance-bank-proposal-batch-failed">
      <template #description>
        <ul class="grid gap-1">
          <li v-for="failure in decisions.failures" :key="failure.proposalId">{{ t('financeBank.proposal.batch.failure', { line: failure.line, message: failure.message }) }}</li>
        </ul>
      </template>
    </UAlert>
    <SharedInlineConfirm
      v-if="decisions.confirmingAll"
      :title="t('financeBank.proposal.batch.title')"
      :description="t('financeBank.proposal.batch.hint')"
      :confirm-label="t('financeBank.proposal.batch.action', { count: decisions.batchIds.length }, decisions.batchIds.length)"
      color="primary"
      :pending="decisions.pending"
      :disabled="!decisions.hydrated || !decisions.batchIds.length"
      @confirm="decisions.confirmAll()"
      @cancel="decisions.confirmingAll = false"
    />
    <div v-else-if="decisions.proposals.length >= 2" class="flex flex-wrap items-center gap-2">
      <UButton color="primary" variant="soft" class="pointer-coarse:min-h-11" icon="i-lucide-check-check" :disabled="!decisions.hydrated || decisions.pending || !decisions.batchIds.length" :label="t('financeBank.proposal.batch.action', { count: decisions.batchIds.length }, decisions.batchIds.length)" data-testid="finance-bank-confirm-all" @click="decisions.confirmingAll = true" />
    </div>
  </div>
</template>
