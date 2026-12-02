<script setup lang="ts">
import type { SalesPublicLine, SalesPublicQuotation } from '@liwan/contracts'
import { formatCurrency } from '@/utils/formatCurrency'

// The lines of a sales document, read-only, with the amounts the server stored and the document's totals. Sections
// head the lines that follow them; notes are plain text. A staff document and the quotation its customer reads share it:
// a staff line also names its product, which then heads the line.
type PanelLine = SalesPublicLine & { product?: { name: string } | null }
const props = defineProps<{ order: Pick<SalesPublicQuotation, 'currency' | 'amount_untaxed' | 'amount_tax' | 'amount_total'> & { tax_applies?: boolean; lines: PanelLine[] } }>()
const { t, locale } = useI18n()
const money = (amount: number) => formatCurrency(amount, props.order.currency.name, locale.value)
const number = (value: number) => new Intl.NumberFormat(locale.value === 'ar' ? 'ar-SA-u-nu-latn' : locale.value, { numberingSystem: 'latn' }).format(value)
const showTax = computed(() => props.order.tax_applies !== false)
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('sales.record.lines')" data-testid="sales-lines-panel">
    <p v-if="!props.order.lines.length" class="text-sm text-muted">{{ t('sales.lines.empty') }}</p>
    <ul v-else class="flex flex-col divide-y divide-default">
      <li v-for="(line, index) in props.order.lines" :key="index" class="py-2" :data-testid="`sales-record-line-${index}`">
        <p v-if="line.kind === 'section'" class="font-semibold text-highlighted">{{ line.name }}</p>
        <p v-else-if="line.kind === 'note'" class="whitespace-pre-line text-sm text-muted">{{ line.name }}</p>
        <div v-else class="flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
          <div class="min-w-0 flex-1">
            <p class="whitespace-pre-line text-sm font-medium text-highlighted">{{ line.product?.name ?? line.name }}</p>
            <p class="text-xs text-muted">
              <bdi dir="ltr" class="tabular-nums">{{ number(line.quantity) }}</bdi> <bdi>{{ line.unit ?? '' }}</bdi> × <bdi dir="ltr" class="tabular-nums">{{ money(line.unit_price) }}</bdi>
              <template v-if="line.discount_percent"> · <bdi class="tabular-nums">{{ t('sales.record.discount', { percent: number(line.discount_percent) }) }}</bdi></template>
            </p>
          </div>
          <div class="text-end text-sm">
            <p class="font-semibold text-highlighted"><bdi dir="ltr" class="tabular-nums">{{ money(line.amount_total) }}</bdi></p>
            <p v-if="showTax" class="text-xs text-muted">{{ t('sales.record.untaxed') }} <bdi dir="ltr" class="tabular-nums">{{ money(line.amount_untaxed) }}</bdi></p>
          </div>
        </div>
      </li>
    </ul>
    <dl class="mt-3 flex flex-col gap-1 border-t border-default pt-3 text-sm tabular-nums">
      <div v-if="showTax" class="flex justify-between gap-4" data-testid="sales-untaxed"><dt class="text-muted">{{ t('sales.record.untaxed') }}</dt><dd><bdi dir="ltr" class="tabular-nums">{{ money(props.order.amount_untaxed) }}</bdi></dd></div>
      <div v-if="showTax" class="flex justify-between gap-4" data-testid="sales-tax"><dt class="text-muted">{{ t('sales.record.tax') }}</dt><dd><bdi dir="ltr" class="tabular-nums">{{ money(props.order.amount_tax) }}</bdi></dd></div>
      <div class="flex justify-between gap-4 font-semibold text-highlighted"><dt>{{ t('sales.columns.total') }}</dt><dd data-testid="sales-total"><bdi dir="ltr" class="tabular-nums">{{ money(props.order.amount_total) }}</bdi></dd></div>
    </dl>
  </SharedRecordSection>
</template>
