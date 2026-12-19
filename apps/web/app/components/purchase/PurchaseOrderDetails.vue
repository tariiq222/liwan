<script setup lang="ts">
import type { PurchaseOrder } from '@liwan/contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { PURCHASE_APPROVAL_TONE, PURCHASE_BILLING_TONE, PURCHASE_RECEIPT_STATE_TONE, PURCHASE_RECEIPT_TONE } from './purchaseStatus'

// The aside of a purchase order: its vendor and dates, the receipt and billing status, the approval it went through (what the
// order already carries: no controls here), its receipts and its note.
const props = defineProps<{ order: PurchaseOrder }>()
const { t } = useI18n()
const approval = computed(() => props.order.approval)
const showApproval = computed(() => approval.value.required || approval.value.state !== null || approval.value.last_decision !== null)
</script>

<template>
  <SharedPropertiesPanel :title="t('purchase.record.details')">
    <SharedPropertyRow :label="t('purchase.columns.vendor')" :value="props.order.vendor.name" data-testid="purchase-vendor" />
    <SharedPropertyRow :label="t('purchase.form.vendorReference')" :value="props.order.vendor_reference || t('purchase.record.none')" />
    <SharedPropertyRow :label="t('purchase.columns.date')"><bdi dir="ltr">{{ formatDate(props.order.order_date) }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t('purchase.form.expectedDate')">
      <bdi v-if="props.order.expected_date" dir="ltr">{{ formatDate(props.order.expected_date) }}</bdi>
      <template v-else>{{ t('purchase.record.none') }}</template>
    </SharedPropertyRow>
    <SharedPropertyRow :label="t('purchase.record.currency')" :value="props.order.currency.name" />
    <SharedPropertyRow :label="t('purchase.columns.receipt')"><SharedStatusBadge :tone="PURCHASE_RECEIPT_TONE[props.order.receipt_status]" :label="t(`purchase.receiptStatus.${props.order.receipt_status}`)" size="sm" /></SharedPropertyRow>
    <SharedPropertyRow :label="t('purchase.columns.billing')"><SharedStatusBadge :tone="PURCHASE_BILLING_TONE[props.order.billing_status]" :label="t(`purchase.billingStatus.${props.order.billing_status}`)" size="sm" /></SharedPropertyRow>
  </SharedPropertiesPanel>
  <SharedPropertiesPanel v-if="showApproval" :title="t('purchase.record.approval')" data-testid="purchase-approval">
    <SharedPropertyRow :label="t('purchase.approval.status')">
      <SharedStatusBadge v-if="approval.state" :tone="PURCHASE_APPROVAL_TONE[approval.state]" :label="t(`purchase.approval.state.${approval.state}`)" size="sm" />
      <template v-else>{{ t('purchase.approval.notSent') }}</template>
    </SharedPropertyRow>
    <template v-if="approval.last_decision">
      <SharedPropertyRow :label="t('purchase.approval.lastDecision')" :value="t(`purchase.approval.decision.${approval.last_decision.decision}`, { name: approval.last_decision.decided_by.name })" />
      <SharedPropertyRow :label="t('purchase.approval.decidedAt')"><bdi dir="ltr">{{ formatDate(approval.last_decision.decided_at) }}</bdi></SharedPropertyRow>
      <p v-if="approval.last_decision.comment" class="whitespace-pre-line text-sm text-default" data-testid="purchase-decision-comment">{{ approval.last_decision.comment }}</p>
    </template>
  </SharedPropertiesPanel>
  <SharedPropertiesPanel v-if="props.order.receipts.length" :title="t('purchase.record.receipts')" data-testid="purchase-receipts">
    <SharedPropertyRow v-for="receipt in props.order.receipts" :key="receipt.id" :label="receipt.name" :data-testid="`purchase-receipt-${receipt.id}`">
      <span class="flex flex-wrap items-center gap-2">
        <SharedStatusBadge :tone="PURCHASE_RECEIPT_STATE_TONE[receipt.state]" :label="t(`purchase.receiptState.${receipt.state}`)" size="sm" />
        <bdi v-if="receipt.received_at" dir="ltr" class="text-xs text-muted">{{ formatDate(receipt.received_at) }}</bdi>
      </span>
    </SharedPropertyRow>
  </SharedPropertiesPanel>
  <SharedPropertiesPanel v-if="props.order.note" :title="t('purchase.form.note')">
    <p class="whitespace-pre-line text-sm text-default" data-testid="purchase-note-text">{{ props.order.note }}</p>
  </SharedPropertiesPanel>
</template>
