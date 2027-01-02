<script setup lang="ts">
import type { PaymentOrderDetail, PaymentOrderTransaction } from '@liwan/contracts'
import type { TableColumn } from '@nuxt/ui'
import { formatLiwanDateTime } from '@liwan/ui/app/composables/calendarDate'
import PaymentOrderRefundForm from '@/components/payments/PaymentOrderRefundForm.vue'
import { paymentTransactionBadge } from '@/composables/paymentOrders'
import { formatCurrency } from '@/utils/formatCurrency'

// The body of an online order's record: its facts, the refund to record while money is due back, what was sold and every
// money move. All amounts are in the order's own currency. The page's heading carries the number and the status.
const props = defineProps<{ order: PaymentOrderDetail }>()
const { t, locale } = useI18n()
const money = (amount: number) => formatCurrency(amount, props.order.currency, locale.value)

const lines = computed(() => props.order.lines.map((line, index) => ({
  id: index,
  description: line.name,
  cells: [{ key: 'quantity', label: t('payments.onlineOrders.lines.quantity'), value: String(line.quantity) }],
  amount: money(line.amount),
})))

const moveBadge = (move: PaymentOrderTransaction) => {
  const { tone, labelKey } = paymentTransactionBadge(move.state)
  return { tone, label: t(labelKey) }
}
const moveColumns = computed<TableColumn<PaymentOrderTransaction>[]>(() => [
  { id: 'kind', header: t('payments.onlineOrders.moves.kind'), meta: { title: true } as TableColumn<PaymentOrderTransaction>['meta'] },
  { id: 'amount', header: t('payments.onlineOrders.moves.amount'), meta: { numeric: true } as TableColumn<PaymentOrderTransaction>['meta'] },
  { id: 'state', header: t('payments.onlineOrders.moves.state') },
  { id: 'date', header: t('payments.onlineOrders.moves.date') },
  { id: 'provider', header: t('payments.onlineOrders.moves.provider') },
  { id: 'reference', header: t('payments.onlineOrders.moves.reference') },
])
</script>

<template>
  <SharedPropertiesPanel :title="t('states.properties')" data-testid="payment-order-properties">
    <SharedPropertyRow :label="t('payments.onlineOrders.columns.customer')" :value="props.order.customer" />
    <SharedPropertyRow :label="t('payments.onlineOrders.columns.date')"><bdi dir="ltr" class="tabular-nums">{{ formatLiwanDateTime(props.order.date) }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t('payments.onlineOrders.columns.total')"><bdi dir="ltr" class="tabular-nums">{{ money(props.order.amount_total) }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t('payments.onlineOrders.columns.received')"><bdi dir="ltr" class="tabular-nums">{{ money(props.order.amount_received) }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t('payments.onlineOrders.columns.toRefund')" data-testid="payment-order-to-refund">
      <bdi v-if="props.order.amount_to_refund > 0" dir="ltr" class="font-semibold tabular-nums">{{ money(props.order.amount_to_refund) }}</bdi>
      <template v-else>{{ t('payments.onlineOrders.refund.unavailable.nothingDue') }}</template>
    </SharedPropertyRow>
  </SharedPropertiesPanel>

  <PaymentOrderRefundForm :order="props.order" />

  <SharedRecordSection variant="panel" :title="t('payments.onlineOrders.lines.title')" data-testid="payment-order-lines">
    <SharedInvoiceLines :lines="lines" />
  </SharedRecordSection>

  <SharedRecordSection variant="list" :title="t('payments.onlineOrders.moves.title')" data-testid="payment-order-moves">
    <SharedDataTable bare :rows="props.order.transactions" :columns="moveColumns" row-key="id" :caption="t('payments.onlineOrders.moves.title')" :empty-text="t('payments.onlineOrders.moves.empty')" empty-icon="i-lucide-arrow-left-right">
      <template #kind-cell="{ row }"><span class="font-medium text-highlighted" :data-testid="`payment-order-move-${row.original.kind}`">{{ t(`payments.onlineOrders.moves.kinds.${row.original.kind}`) }}</span></template>
      <template #amount-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ money(row.original.amount) }}</bdi></template>
      <template #state-cell="{ row }"><SharedStatusBadge size="sm" v-bind="moveBadge(row.original)" /></template>
      <template #date-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ formatLiwanDateTime(row.original.date) }}</bdi></template>
      <template #provider-cell="{ row }">{{ row.original.provider }}</template>
      <template #reference-cell="{ row }"><bdi dir="ltr" class="break-all">{{ row.original.reference || '—' }}</bdi></template>
    </SharedDataTable>
  </SharedRecordSection>
</template>
