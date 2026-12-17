<script setup lang="ts">
import type { PaymentRecordState } from './usePaymentRecord'

// The header actions of a payment record page: post (gated by finance.payments.post + approval/segregation), edit and menu.
defineProps<{ record: PaymentRecordState }>()
const { t } = useI18n()
</script>

<template>
  <template v-if="record.actions">
    <UButton
      v-if="record.actions.offers('post') && !record.editing"
      color="primary"
      icon="i-lucide-check"
      :loading="record.posting"
      :disabled="!record.hydrated || record.busy || !record.actions.can('post')"
      :label="t('financeDocuments.payments.post')"
      data-testid="finance-payment-post"
      @click="record.post()"
    />
    <UButton
      v-if="record.actions.offers('edit') && !record.editing"
      color="neutral"
      variant="outline"
      icon="i-lucide-pencil"
      :disabled="!record.hydrated || record.busy || !record.actions.can('edit') || !!record.payment?.approval.frozen"
      :label="t('app.edit')"
      data-testid="finance-payment-edit"
      @click="record.editing = true"
    />
    <SharedRowActions
      v-if="record.menu.length && !record.editing"
      :actions="record.menu"
      :label="t('financeDocuments.payments.actionsFor', { name: record.title })"
      :disabled="record.busy"
    />
  </template>
</template>
