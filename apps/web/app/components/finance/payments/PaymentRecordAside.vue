<script setup lang="ts">
import Money from '../invoices/Money.vue'
import PaymentExchangeDifference from './PaymentExchangeDifference.vue'
import { withholdingCancelled } from './paymentModel'
import type { PaymentRecordState } from './usePaymentRecord'

// The aside properties of a payment record page, including paired transfer payment link when present.
defineProps<{ record: PaymentRecordState }>()
const { t } = useI18n()
</script>

<template>
  <SharedPropertiesPanel v-if="record.payment">
    <SharedPropertyRow :label="t('financeDocuments.columns.number')"><bdi>{{ record.title }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t('financeDocuments.payments.type')" :value="t(`financeDocuments.payments.types.${record.payment.payment_type}`)" />
    <SharedPropertyRow :label="t('financeDocuments.payments.partner')" :value="record.payment.partner?.name ?? null" />
    <SharedPropertyRow :label="t('financeDocuments.record.journal')" :value="record.payment.journal.name" />
    <SharedPropertyRow :label="t('financeDocuments.columns.date')"><bdi dir="ltr" class="tabular-nums">{{ record.payment.date }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t('financeDocuments.payments.amount')">
      <Money :amount="record.payment.amount" :currency="record.payment.currency" />
      <PaymentExchangeDifference :payment="record.payment" :currency="record.companyCurrency" />
    </SharedPropertyRow>
    <SharedPropertyRow v-if="record.payment.withholding_lines.length && !withholdingCancelled(record.payment.withholding_lines)" :label="t('financeDocuments.payments.withholding.netAmount')" data-testid="finance-payment-net-amount">
      <Money :amount="record.payment.net_amount" :currency="record.payment.currency" />
    </SharedPropertyRow>
    <SharedPropertyRow v-if="record.payment.unallocated > 0" :label="t('financeDocuments.payments.unallocated')">
      <Money :amount="record.payment.unallocated" :currency="record.payment.currency" />
    </SharedPropertyRow>
    <SharedPropertyRow :label="t('financeDocuments.payments.memo')" :value="record.payment.memo || null" />
    <SharedPropertyRow v-if="record.payment.paired_payment && record.pairedTo" :label="t('financeDocuments.payments.pairedPayment')">
      <NuxtLink :to="record.pairedTo" class="font-semibold text-primary hover:underline" data-testid="finance-payment-paired-link">
        <bdi>{{ record.payment.paired_payment.name || `${t('financeDocuments.payments.draftNumber')} #${record.payment.paired_payment.id}` }}</bdi>
      </NuxtLink>
    </SharedPropertyRow>
  </SharedPropertiesPanel>
</template>
