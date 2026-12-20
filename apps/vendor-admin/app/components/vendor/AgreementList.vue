<script setup lang="ts">
import type { Agreement } from '@liwan/commercial-contracts'
import { cadenceLabel, formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { agreementBadge, agreementPath } from '@/utils/vendorAgreements'
import { sar } from '@/utils/vendorCommercial'
import { formatBusinessDate } from '@/utils/vendorTime'
// One row per agreement of one customer, in the order given.
defineProps<{ agreements: Agreement[]; now: Date }>()
const { t, locale } = useI18n(); const route = useRoute()
</script>
<template>
  <ul class="divide-y divide-default">
    <li v-for="a in agreements" :key="a.id" class="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-3" data-testid="agreement-row">
      <div class="min-w-0">
        <NuxtLink :to="{ path: agreementPath(a.customer_id, a.id), query: { returnTo: route.fullPath } }" class="font-medium hover:underline">{{ t('vendor.agreements.number', { version: a.version }) }}</NuxtLink>
        <p class="text-xs text-muted"><bdi dir="ltr" class="tabular-nums">{{ formatBusinessDate(a.created_at) }}</bdi> · {{ a.seller?.display_name ?? t('vendor.agreements.beforeAgreements') }}</p>
      </div>
      <div class="grid gap-1 sm:justify-items-end">
        <div class="flex flex-wrap items-center gap-3">
          <span class="text-sm"><bdi dir="ltr" class="font-semibold tabular-nums">{{ formatCommercialMoney(sar(a.terms.recurring_minor), locale) }}</bdi> · {{ cadenceLabel(a.terms.cadence, t) }}</span>
          <SharedStatusBadge :tone="agreementBadge(a).tone" :label="t(agreementBadge(a).labelKey)" />
        </div>
        <VendorAgreementTurn :agreement="a" :now="now" />
      </div>
    </li>
  </ul>
</template>
