<script setup lang="ts">
import type { FxRevaluationPreview } from '@liwan/contracts'
import Money from '../invoices/Money.vue'
import { formatAmount } from '../invoices/formatAmount'
import { formatRate } from './currencyModel'

// The figures of a revaluation (a preview or a posted run): the gain, the loss and the net in the company currency, then
// the same three per foreign currency with the rate used, when the preview reports it.
defineProps<{
  totals: { gain: number; loss: number; net: number }
  byCurrency: FxRevaluationPreview['by_currency']
  rates?: FxRevaluationPreview['rates']
}>()
const { t } = useI18n()
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)" data-testid="finance-fx-summary">
    <div class="liwan-auto-grid gap-(--liwan-gap-card)">
      <SharedMetricTile density="compact" tone="success" icon="i-lucide-trending-up" :label="t('financeCurrency.fx.totals.gain')" :value="formatAmount(totals.gain)" value-dir="ltr" data-testid="finance-fx-gain" />
      <SharedMetricTile density="compact" tone="danger" icon="i-lucide-trending-down" :label="t('financeCurrency.fx.totals.loss')" :value="formatAmount(totals.loss)" value-dir="ltr" data-testid="finance-fx-loss" />
      <SharedMetricTile density="compact" :tone="totals.net < 0 ? 'danger' : 'neutral'" icon="i-lucide-scale" :label="t('financeCurrency.fx.totals.net')" :value="formatAmount(totals.net)" value-dir="ltr" data-testid="finance-fx-net" />
    </div>
    <SharedRecordSection v-if="byCurrency.length" variant="list" :title="t('financeCurrency.fx.byCurrency')">
      <ul class="divide-y divide-default">
        <li v-for="row in byCurrency" :key="row.currency" class="flex flex-wrap items-center justify-between gap-3 p-(--liwan-card-pad) text-sm" :data-testid="`finance-fx-currency-${row.currency}`">
          <span class="flex items-center gap-2">
            <bdi dir="ltr" class="font-semibold text-highlighted">{{ row.currency }}</bdi>
            <template v-for="rate in (rates ?? []).filter(item => item.currency === row.currency)" :key="rate.date">
              <span class="text-muted">{{ t('financeCurrency.fx.rateOn', { date: rate.date }) }} <bdi dir="ltr" class="tabular-nums">{{ formatRate(rate.rate) }}</bdi></span>
            </template>
          </span>
          <span class="flex flex-wrap items-center gap-4">
            <span>{{ t('financeCurrency.fx.totals.gain') }} <Money :amount="row.gain" /></span>
            <span>{{ t('financeCurrency.fx.totals.loss') }} <Money :amount="row.loss" /></span>
            <span class="font-semibold">{{ t('financeCurrency.fx.totals.net') }} <Money :amount="row.net" /></span>
          </span>
        </li>
      </ul>
    </SharedRecordSection>
  </div>
</template>
