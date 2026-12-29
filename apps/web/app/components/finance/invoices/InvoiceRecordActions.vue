<script setup lang="ts">
import { usePaymentLinkAction } from '@/composables/usePaymentLinks'
import InvoicePrintControl from './InvoicePrintControl.vue'
import type { InvoiceRecordState } from './useInvoiceRecord'

// The header actions of a document's record page: the one that moves it forward, edit, the PDF and a menu for the rest.
// The payment link belongs to the payments service: it copies the customer's pay-by-link address for a customer invoice still owing.
const props = defineProps<{ record: InvoiceRecordState }>()
const { t } = useI18n()
const paymentLink = usePaymentLinkAction(() => props.record.invoice)
</script>

<template>
  <template v-if="record.actions">
    <UButton v-if="record.actions.offers('post') && !record.editing" color="primary" icon="i-lucide-check" :loading="record.posting" :disabled="!record.hydrated || record.busy || !record.actions.can('post')" :label="t('financeDocuments.actions.post')" data-testid="finance-invoice-post" @click="record.change('post')" />
    <UButton v-if="record.actions.offers('register_payment')" color="primary" icon="i-lucide-banknote" :to="record.paymentTo" :disabled="!record.hydrated || record.busy || !record.actions.can('register_payment')" :label="t('financeDocuments.actions.registerPayment')" data-testid="finance-invoice-register-payment" />
    <UButton v-if="record.actions.offers('send') && !record.mailed" color="neutral" variant="outline" icon="i-lucide-mail" :loading="record.sending" :disabled="!record.hydrated || record.busy || !record.actions.can('send')" :label="t('financeDocuments.actions.send')" data-testid="finance-invoice-send" @click="record.confirming = 'send'" />
    <UButton v-if="paymentLink.offered.value" color="neutral" variant="outline" icon="i-lucide-link" :loading="paymentLink.pending.value" :disabled="!record.hydrated || record.busy" :label="t('payments.link.action')" data-testid="finance-invoice-payment-link" @click="paymentLink.copyLink" />
    <UButton v-if="record.actions.offers('edit') && !record.editing" color="neutral" variant="outline" icon="i-lucide-pencil" :disabled="!record.hydrated || record.busy || !record.actions.can('edit') || !!record.invoice?.approval.frozen" :label="t('app.edit')" data-testid="finance-invoice-edit" @click="record.editing = true" />
    <InvoicePrintControl v-if="record.actions.can('pdf') && record.invoice?.state === 'posted' && record.invoice.move_type === 'out_invoice' && record.invoice.zatca != null && !record.invoice.debit_origin" :pdf-href="record.pdfHref" />
    <UButton v-if="record.actions.can('pdf')" color="neutral" variant="outline" icon="i-lucide-download" :href="record.pdfHref" external :label="t('financeDocuments.actions.pdf')" data-testid="finance-invoice-pdf" />
    <SharedRowActions v-if="record.menu.length" :actions="record.menu" :label="t('financeDocuments.actions.menuFor', { name: record.title })" :disabled="record.busy" />
  </template>
</template>
