<script setup lang="ts">
import type { PurchaseOrder } from '@liwan/contracts'
import { formatCurrency } from '@/utils/formatCurrency'

// The lines of a purchase order, read-only, with the amounts the server stored, what was received and billed of each
// line, and the order's totals (untaxed: the vendor bill decides the VAT).
const props = defineProps<{ order: Pick<PurchaseOrder, 'currency' | 'amount_untaxed' | 'amount_total' | 'lines'> }>()
const { t, locale } = useI18n()
const money = (amount: number) => formatCurrency(amount, props.order.currency.name, locale.value)
const number = (value: number) => new Intl.NumberFormat(locale.value === 'ar' ? 'ar-SA-u-nu-latn' : locale.value, { numberingSystem: 'latn' }).format(value)
const showUntaxed = computed(() => props.order.amount_untaxed !== props.order.amount_total)
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('purchase.record.lines')" data-testid="purchase-lines-panel">
    <p v-if="!props.order.lines.length" class="text-sm text-muted">{{ t('purchase.lines.empty') }}</p>
    <ul v-else class="flex flex-col divide-y divide-default">
      <li v-for="(line, index) in props.order.lines" :key="line.id" class="py-2" :data-testid="`purchase-record-line-${index}`">
        <div class="flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
          <div class="min-w-0 flex-1">
            <p class="whitespace-pre-line text-sm font-medium text-highlighted">{{ line.product.name }}</p>
            <p v-if="line.description && line.description !== line.product.name" class="whitespace-pre-line text-xs text-muted">{{ line.description }}</p>
            <p class="text-xs text-muted">
              <bdi dir="ltr" class="tabular-nums">{{ number(line.quantity) }}</bdi> <bdi>{{ line.unit ?? '' }}</bdi> × <bdi dir="ltr" class="tabular-nums">{{ money(line.unit_price) }}</bdi>
            </p>
            <p class="text-xs text-muted" :data-testid="`purchase-record-line-${index}-progress`">
              {{ t('purchase.record.received') }} <bdi dir="ltr" class="tabular-nums">{{ number(line.received_quantity) }}</bdi>
              · {{ t('purchase.record.billed') }} <bdi dir="ltr" class="tabular-nums">{{ number(line.billed_quantity) }}</bdi>
            </p>
          </div>
          <p class="text-end text-sm font-semibold text-highlighted"><bdi dir="ltr" class="tabular-nums">{{ money(line.subtotal) }}</bdi></p>
        </div>
      </li>
    </ul>
    <dl class="mt-3 flex flex-col gap-1 border-t border-default pt-3 text-sm tabular-nums">
      <div v-if="showUntaxed" class="flex justify-between gap-4" data-testid="purchase-untaxed"><dt class="text-muted">{{ t('purchase.record.untaxed') }}</dt><dd><bdi dir="ltr" class="tabular-nums">{{ money(props.order.amount_untaxed) }}</bdi></dd></div>
      <div class="flex justify-between gap-4 font-semibold text-highlighted"><dt>{{ t('purchase.columns.total') }}</dt><dd data-testid="purchase-total"><bdi dir="ltr" class="tabular-nums">{{ money(props.order.amount_total) }}</bdi></dd></div>
    </dl>
  </SharedRecordSection>
</template>
