<script setup lang="ts">
import FinanceApprovalPanel from '../FinanceApprovalPanel.vue'
import FinanceBlockedNotice from '../FinanceBlockedNotice.vue'
import Money from '../invoices/Money.vue'
import PaymentWithholdingLines from '../payments/PaymentWithholdingLines.vue'
import ChequeForm from './ChequeForm.vue'
import type { ChequeRecordState } from './useChequeRecord'

defineProps<{ record: ChequeRecordState }>()
const { t } = useI18n()
</script>

<template>
  <UAlert v-if="record.actionError" role="alert" color="error" variant="subtle" :title="record.actionError" data-testid="finance-cheque-record-error" />
  <template v-if="record.cheque && record.actions">
    <FinanceBlockedNotice :reasons="record.actions.reasons" />
    <SharedInlineConfirm
      v-if="record.confirmation"
      :title="record.confirmation.title"
      :description="record.confirmation.description"
      :confirm-label="record.confirmation.confirmLabel"
      :color="record.confirmation.color"
      :pending="record.busy"
      :disabled="!record.hydrated"
      @confirm="record.applyConfirmation()"
      @cancel="record.confirming = null"
    />
    <SharedInlineConfirm
      v-else-if="record.confirming === 'bounce'"
      color="error"
      :title="t('financeCheques.bounce.title', { name: record.title })"
      :description="t('financeCheques.bounce.hint')"
      :confirm-label="t('financeCheques.actions.bounce')"
      :pending="record.busy"
      :disabled="!record.hydrated || !record.bounceDate || !record.bounceReason.trim()"
      data-testid="finance-cheque-bounce"
      @confirm="record.applyConfirmation()"
      @cancel="record.confirming = null"
    >
      <div class="liwan-auto-grid">
        <UFormField :label="t('financeCheques.bounce.date')" required>
          <SharedDateField id="finance-cheque-bounce-date" v-model="record.bounceDate" :disabled="!record.hydrated" />
        </UFormField>
        <UFormField :label="t('financeCheques.bounce.reason')" required>
          <UInput id="finance-cheque-bounce-reason" v-model="record.bounceReason" maxlength="255" :disabled="!record.hydrated" data-testid="finance-cheque-bounce-reason" />
        </UFormField>
      </div>
    </SharedInlineConfirm>
    <SharedInlineConfirm
      v-else-if="record.confirming === 'mark-printed'"
      :title="t('financeCheques.print.title')"
      :description="t('financeCheques.print.hint')"
      :confirm-label="t('financeCheques.actions.markPrinted')"
      :pending="record.busy"
      :disabled="!record.hydrated"
      data-testid="finance-cheque-print"
      @confirm="record.applyConfirmation()"
      @cancel="record.confirming = null"
    >
      <UFormField :label="t('financeCheques.form.number')" :help="t('financeCheques.print.numberHelp')">
        <UInput id="finance-cheque-print-number" v-model="record.printNumber" dir="ltr" maxlength="18" :disabled="!record.hydrated" />
      </UFormField>
    </SharedInlineConfirm>

    <ChequeForm v-if="record.editing && record.actions.can('edit')" :key="record.cheque.id" :cheque="record.cheque" @saved="record.editing = false" @cancel="record.editing = false" />

    <FinanceApprovalPanel family="payments" :record-id="record.cheque.id" :approval="record.cheque.approval" :disabled="record.busy" @conflict="record.retry()" />

    <SharedRecordSection
      v-if="record.cheque.withholding_lines.length"
      variant="panel"
      :title="t('financeDocuments.payments.withholding.recordTitle')"
      :description="t('financeDocuments.payments.withholding.recordHint')"
      data-testid="finance-cheque-withholding-section"
    >
      <PaymentWithholdingLines
        :amount="record.cheque.amount"
        :net-amount="record.cheque.net_amount"
        :currency="record.cheque.currency"
        :lines="record.cheque.withholding_lines"
      />
    </SharedRecordSection>

    <SharedRecordSection v-if="record.cheque.intended_allocations.length" variant="panel" :title="t('financeCheques.allocations')" data-testid="finance-cheque-allocations">
      <ul class="grid gap-2">
        <SharedSubCard v-for="item in record.cheque.intended_allocations" :key="item.invoice.id" as="li" class="flex flex-wrap items-center justify-between gap-3 text-sm">
          <span class="font-medium text-highlighted"><bdi>{{ item.invoice.name }}</bdi></span>
          <Money :amount="item.amount" :currency="item.currency" />
        </SharedSubCard>
      </ul>
    </SharedRecordSection>
  </template>
</template>
