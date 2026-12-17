<script setup lang="ts">
import type { ChequeDepositRecordState } from './useChequeDepositRecord'

// The header actions of a cheque deposit record: validate (gated by finance.payments.post), edit while draft, PDF and the reset/delete menu.
defineProps<{ record: ChequeDepositRecordState }>()
const { t } = useI18n()
</script>

<template>
  <template v-if="record.actions">
    <UButton
      v-if="record.actions.offers('validate') && !record.editing"
      color="primary"
      icon="i-lucide-check"
      :disabled="!record.hydrated || record.busy || !record.actions.can('validate')"
      :label="t('financeCheques.deposits.validate')"
      data-testid="finance-cheque-deposit-validate"
      @click="record.confirming = 'validate'"
    />
    <UButton
      v-if="record.actions.offers('edit') && !record.editing"
      color="neutral"
      variant="outline"
      icon="i-lucide-pencil"
      :disabled="!record.hydrated || record.busy || !record.actions.can('edit')"
      :label="t('app.edit')"
      data-testid="finance-cheque-deposit-edit"
      @click="record.editing = true"
    />
    <UButton
      v-if="record.actions.can('pdf')"
      color="neutral"
      variant="outline"
      icon="i-lucide-download"
      :href="record.pdfHref"
      external
      :label="t('financeCheques.actions.pdf')"
      data-testid="finance-cheque-deposit-pdf"
    />
    <SharedRowActions v-if="record.menu.length && !record.editing" :actions="record.menu" :label="t('financeCheques.actionsFor', { name: record.title })" :disabled="record.busy" />
  </template>
</template>
