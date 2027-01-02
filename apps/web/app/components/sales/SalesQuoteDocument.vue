<script setup lang="ts">
import type { SalesPublicQuotation } from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { COMPANY_TIME_ZONE } from '@/utils/companyDay'
import { quoteView, type QuoteView } from '@/composables/sales/salesQuote'
import { formatCurrency } from '@/utils/formatCurrency'
import SalesOrderLinesPanel from './SalesOrderLinesPanel.vue'

// The quotation as its customer reads it: an above-the-fold summary hero (status, grand total and validity), who it is
// for with the issuer's registration details and dates, the lines with the totals, and the terms.
const props = defineProps<{ quote: SalesPublicQuotation }>()
const { t, locale } = useI18n()

const VIEW_TONE: Record<QuoteView, StatusTone> = {
  open: 'info',
  accepted: 'success',
  declined: 'destructive',
  confirmed: 'success',
  cancelled: 'neutral',
  expired: 'warning',
  notOffered: 'neutral',
}
const view = computed(() => quoteView(props.quote))
const totalText = computed(() => formatCurrency(props.quote.amount_total, props.quote.currency.name, locale.value))
const issuedDate = computed(() => formatDate(props.quote.date, COMPANY_TIME_ZONE))
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)" data-testid="quote-document">
    <SharedSubCard tone="tinted" class="flex flex-wrap items-center justify-between gap-(--liwan-gap-card)" data-testid="quote-hero">
      <div class="grid gap-1">
        <span class="text-xs text-muted">{{ t('sales.quote.summaryTotal') }}</span>
        <bdi dir="ltr" class="font-display text-2xl font-bold text-highlighted tabular-nums" data-testid="quote-hero-total">{{ totalText }}</bdi>
      </div>
      <div class="flex flex-col items-end gap-1.5">
        <SharedStatusBadge :tone="VIEW_TONE[view]" :label="t(`sales.quote.statusLabel.${view}`)" size="sm" data-testid="quote-hero-status" />
        <p v-if="props.quote.validity_date" class="text-xs text-muted" data-testid="quote-hero-validity">
          {{ t('sales.quote.validUntil') }}: <bdi dir="ltr" class="tabular-nums">{{ formatDate(props.quote.validity_date) }}</bdi>
        </p>
      </div>
    </SharedSubCard>
    <SharedPropertiesPanel :title="t('sales.quote.details')">
      <SharedPropertyRow :label="t('sales.quote.number')" data-testid="quote-number"><bdi dir="ltr" class="tabular-nums">{{ props.quote.number }}</bdi></SharedPropertyRow>
      <SharedPropertyRow :label="t('sales.columns.customer')" :value="props.quote.customer_name" data-testid="quote-customer" />
      <SharedPropertyRow :label="t('sales.columns.date')"><bdi dir="ltr" class="tabular-nums">{{ issuedDate }}</bdi></SharedPropertyRow>
      <SharedPropertyRow :label="t('sales.quote.validUntil')" data-testid="quote-validity">
        <bdi v-if="props.quote.validity_date" dir="ltr" class="tabular-nums">{{ formatDate(props.quote.validity_date) }}</bdi>
        <template v-else>{{ t('sales.record.noValidity') }}</template>
      </SharedPropertyRow>
      <SharedPropertyRow v-if="props.quote.company_vat" :label="t('sales.quote.vatNumber')" data-testid="quote-company-vat">
        <bdi dir="ltr" class="tabular-nums">{{ props.quote.company_vat }}</bdi>
      </SharedPropertyRow>
      <SharedPropertyRow v-if="props.quote.company_registry" :label="t('sales.quote.registryNumber')" data-testid="quote-company-registry">
        <bdi dir="ltr" class="tabular-nums">{{ props.quote.company_registry }}</bdi>
      </SharedPropertyRow>
    </SharedPropertiesPanel>
    <SharedPropertiesPanel v-if="props.quote.subscription_terms" :title="t('sales.subscription.title')" data-testid="quote-subscription-terms">
      <SharedPropertyRow :label="t('sales.subscription.cycleLabel')" :value="t(`sales.subscription.cycle.${props.quote.subscription_terms.cycle}`)" data-testid="quote-subscription-cycle" />
      <SharedPropertyRow :label="t('sales.subscription.foundingEnds')" data-testid="quote-first-billing-day">
        <bdi dir="ltr" class="tabular-nums">{{ formatDate(props.quote.subscription_terms.founding_ends_on) }}</bdi>
      </SharedPropertyRow>
      <p class="text-sm text-muted">{{ t('sales.quote.foundingPeriod') }}</p>
    </SharedPropertiesPanel>
    <SalesOrderLinesPanel :order="props.quote" />
    <SharedRecordSection v-if="props.quote.terms" variant="panel" :title="t('sales.form.terms')">
      <p class="whitespace-pre-line text-sm text-default" data-testid="quote-terms">{{ props.quote.terms }}</p>
    </SharedRecordSection>
  </div>
</template>
