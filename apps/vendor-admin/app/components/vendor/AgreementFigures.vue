<script setup lang="ts">
import type { AgreementFlow, AgreementTerms, SubscriptionView } from '@liwan/commercial-contracts'
import { cadenceLabel, formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { dealFigures, issuedFigures } from '@/utils/vendorAgreements'
import { sar } from '@/utils/vendorCommercial'
import { formatBusinessDate } from '@/utils/vendorTime'
// What the customer pays and when, shown before anything is confirmed. `from` is the agreement in force, for a change. With `amountsOnly` the days and what is due now are left out: it was paid, or the subscription ends. `issued` is where an issued agreement stands: its amounts are the stored ones; only a draft's are worked out here.
const props = defineProps<{ terms: AgreementTerms; from: AgreementTerms | null; subscription: SubscriptionView | null; amountsOnly?: boolean; issued?: AgreementFlow | null }>()
const { t, locale } = useI18n()
const now = new Date()
const figures = computed(() => {
  const planned = dealFigures(props.terms, props.from, props.subscription, now)
  return props.issued ? issuedFigures(planned, props.issued) : planned
})
const amount = (minor: number) => formatCommercialMoney(sar(minor), locale.value)
</script>
<template>
  <div class="grid gap-3 text-sm" data-testid="agreement-figures" :data-kind="figures.kind">
  <dl class="grid gap-3">
    <div v-if="figures.first_invoice_minor !== null"><dt class="text-muted">{{ t(figures.kind === 'renewal' ? 'vendor.agreements.figures.renewalInvoice' : 'vendor.agreements.figures.firstInvoice') }}</dt><dd class="font-semibold tabular-nums"><bdi dir="ltr">{{ amount(figures.first_invoice_minor) }}</bdi></dd></div>
    <div><dt class="text-muted">{{ t('vendor.agreements.figures.recurring') }} · {{ cadenceLabel(terms.cadence, t) }}</dt><dd class="font-semibold tabular-nums"><bdi dir="ltr">{{ amount(terms.recurring_minor) }}</bdi></dd></div>
    <template v-if="!amountsOnly">
      <div><dt class="text-muted">{{ t('vendor.agreements.figures.dueNow') }}</dt><dd v-if="figures.due_now_minor !== null" class="font-semibold tabular-nums"><bdi dir="ltr">{{ amount(figures.due_now_minor) }}</bdi></dd><dd v-else data-testid="agreement-due-unknown">{{ t('vendor.agreements.figures.dueUnknown') }}</dd></div>
      <div><dt class="text-muted">{{ t('vendor.agreements.figures.dueOn') }}</dt><dd><bdi v-if="figures.due_on" dir="ltr" class="font-semibold tabular-nums">{{ formatBusinessDate(figures.due_on) }}</bdi><template v-else>{{ t(figures.due_now_minor === 0 ? 'vendor.agreements.figures.nothingDue' : 'vendor.agreements.figures.dueOnInvoice') }}</template></dd></div>
      <div><dt class="text-muted">{{ t('vendor.agreements.figures.startsOn') }}</dt><dd><bdi v-if="figures.starts_on" dir="ltr" class="font-semibold tabular-nums">{{ formatBusinessDate(figures.starts_on) }}</bdi><template v-else>{{ t('vendor.agreements.figures.onPayment') }}</template></dd></div>
    </template>
  </dl>
  <p v-if="!amountsOnly" class="text-muted">{{ t(`vendor.agreements.figures.note.${figures.kind}`) }}</p>
  </div>
</template>
