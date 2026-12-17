<script setup lang="ts">
import FinanceApprovalPanel from '../FinanceApprovalPanel.vue'
import FinanceBlockedNotice from '../FinanceBlockedNotice.vue'
import Money from '../invoices/Money.vue'
import PaymentAllocate from './PaymentAllocate.vue'
import PaymentEditPanel from './PaymentEditPanel.vue'
import PaymentWithholdingLines from './PaymentWithholdingLines.vue'
import type { PaymentRecordState } from './usePaymentRecord'

// The main column of a payment record page: errors, blocked notices, inline confirmations, approval panel,
// draft intended allocations (distinct from reconciled invoices), and settled invoices.
defineProps<{ record: PaymentRecordState }>()
const { t } = useI18n()
</script>

<template>
  <UAlert
    v-if="record.actionError"
    role="alert"
    color="error"
    variant="subtle"
    :title="record.actionError"
    data-testid="finance-payment-record-error"
  />

  <template v-if="record.payment && record.actions">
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

    <PaymentEditPanel
      v-if="record.editing && record.actions.can('edit') && !record.payment.approval.frozen"
      :key="record.payment.id"
      :payment="record.payment"
      @done="record.editing = false"
      @cancel="record.editing = false"
    />

    <PaymentAllocate
      v-if="record.allocating && record.actions.can('allocate')"
      :payment="record.payment"
      @done="record.allocating = false"
      @cancel="record.allocating = false"
    />

    <FinanceApprovalPanel
      family="payments"
      :record-id="record.payment.id"
      :approval="record.payment.approval"
      :disabled="record.busy"
      @conflict="record.retry()"
    />

    <SharedRecordSection
      v-if="record.payment.intended_allocations.length"
      variant="panel"
      :title="t('financeDocuments.payments.intendedAllocations.title')"
      :description="t('financeDocuments.payments.intendedAllocations.hint')"
      data-testid="finance-payment-intended-allocations"
    >
      <ul class="grid gap-2">
        <SharedSubCard
          v-for="item in record.payment.intended_allocations"
          :key="item.invoice.id"
          as="li"
          class="flex flex-wrap items-center justify-between gap-3 text-sm"
        >
          <span class="font-medium text-highlighted"><bdi>{{ item.invoice.name }}</bdi></span>
          <Money :amount="item.amount" :currency="item.currency" />
        </SharedSubCard>
      </ul>
    </SharedRecordSection>

    <SharedRecordSection
      v-if="record.payment.withholding_lines.length"
      variant="panel"
      :title="t('financeDocuments.payments.withholding.recordTitle')"
      :description="t('financeDocuments.payments.withholding.recordHint')"
      data-testid="finance-payment-withholding-section"
    >
      <PaymentWithholdingLines
        :amount="record.payment.amount"
        :net-amount="record.payment.net_amount"
        :currency="record.payment.currency"
        :lines="record.payment.withholding_lines"
      />
    </SharedRecordSection>

    <SharedRecordSection
      v-if="record.payment.invoices.length"
      variant="panel"
      :title="t('financeDocuments.payments.settledInvoices')"
      data-testid="finance-payment-settled-invoices"
    >
      <ul class="grid gap-2">
        <SharedSubCard
          v-for="invoice in record.payment.invoices"
          :key="invoice.id"
          as="li"
          class="text-sm font-medium text-highlighted"
        >
          <bdi>{{ invoice.name }}</bdi>
        </SharedSubCard>
      </ul>
    </SharedRecordSection>
  </template>
</template>
