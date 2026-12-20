<script setup lang="ts">
import type { CustomerAgreement } from '@liwan/commercial-contracts'
import { humanizeId } from '@liwan/ui/app/utils/humanizeId'
import { agreementMoney, agreementStorageGb, agreementTerm, formatSubscriptionMoney, riyadhDayText } from '@/utils/subscription'

// What was agreed, as the tenant sees it: the applications, the capacity, the amount and its cycle, the term, and the one date its flow names. One
// waiting to start says when it starts and, for a first deal, the setup fee; the invoice or order its turn is about shows with its
// stored total (`flow.amount`), never a figure worked out here. Nothing of how it was priced. A converted agreement may hold no application or a storage that is not whole gigabytes: both are shown as they are.
const props = defineProps<{ agreement: CustomerAgreement; waiting?: boolean; firstDeal?: boolean; withoutAmounts?: boolean; trial?: boolean }>()
const flow = computed(() => props.agreement.flow)
/** The day of the flow under its own name: the last day to pay, the last day of the subscription, the end of the trial or the renewal. */
const day = computed(() => {
  const { next, reason, on } = flow.value
  if (!on) return null
  if (next === 'pay') return { id: 'agreement-due-day', label: 'subscription.agreement.dueDay', on }
  if (reason === 'ending') return { id: 'agreement-end-day', label: 'subscription.agreement.endDay', on }
  if (props.waiting) return null
  return props.trial ? { id: 'agreement-trial-end', label: 'subscription.agreement.trialEnds', on } : { id: 'agreement-renewal', label: 'subscription.summary.renewal', on }
})
/** When a waiting agreement starts: on the renewal day, or once its invoice is paid, which names no day. */
const starts = computed(() => {
  const { next, reason, on } = flow.value
  // A setup that takes longer starts once it is done: its date is the day the money goes back, not a start.
  if (!props.waiting || reason === 'ending' || reason === 'refunded' || reason === 'setup_delayed' || reason === 'setup_overdue') return null
  if (next === 'pay' || reason === 'under_review') return t('subscription.agreement.startsAfterPayment')
  return on ? t('subscription.agreement.startsOnRenewal', { date: riyadhDayText(on) }) : null
})
/** What the stored total of the flow is: money already returned, the first invoice, what a change asks now or the open invoice. */
const amountLabel = computed(() => {
  if (flow.value.reason === 'refunded') return 'subscription.agreement.returnedAmount'
  if (!props.waiting) return 'subscription.agreement.openInvoice'
  return props.firstDeal ? 'subscription.agreement.firstInvoiceTotal' : 'subscription.agreement.dueNow'
})
const { t, te, locale } = useI18n()
const appLabel = (app: string) => (te(`subscription.apps.${app}`) ? t(`subscription.apps.${app}`) : humanizeId(app))
const money = (minor: number) => formatSubscriptionMoney(agreementMoney(props.agreement, minor), locale.value)
const count = (n: number) => new Intl.NumberFormat(locale.value.startsWith('ar') ? 'ar-SA-u-nu-latn' : 'en-US').format(n)
const term = computed(() => agreementTerm(props.agreement))
</script>
<template>
  <dl class="divide-y divide-default" data-slot="agreement" :data-status="agreement.status">
    <SharedPropertyRow v-if="starts" :label="t('subscription.agreement.starts')" data-testid="agreement-starts">{{ starts }}</SharedPropertyRow>
    <SharedPropertyRow :label="t('subscription.agreement.apps')">
      <p v-if="!agreement.apps.length" class="text-muted" data-testid="agreement-no-apps">{{ t('subscription.agreement.noApps') }}</p>
      <ul v-else class="flex flex-wrap gap-2" data-testid="agreement-apps"><li v-for="app in agreement.apps" :key="app"><SharedStatusBadge tone="neutral" variant="subtle" :label="appLabel(app)" /></li></ul>
    </SharedPropertyRow>
    <SharedPropertyRow :label="t('subscription.agreement.users')" :value="count(agreement.users)" data-testid="agreement-users" />
    <SharedPropertyRow :label="t('subscription.agreement.storage')" :value="t('subscription.agreement.storageValue', { gb: count(agreementStorageGb(agreement)) }, agreementStorageGb(agreement))" data-testid="agreement-storage" />
    <SharedPropertyRow :label="t('subscription.agreement.branches')" :value="count(agreement.extra_branches)" data-testid="agreement-branches" />
    <SharedPropertyRow v-if="!withoutAmounts" :label="t('subscription.agreement.amount')" data-testid="agreement-amount">
      <span class="tabular-nums">{{ money(agreement.recurring_minor) }}</span>
      <span class="text-muted"> · {{ t(`subscription.cadence.${agreement.cadence.unit}`, { count: agreement.cadence.count }) }}</span>
    </SharedPropertyRow>
    <SharedPropertyRow v-if="!withoutAmounts && waiting && firstDeal && agreement.setup_fee_minor > 0" :label="t('subscription.agreement.setupFee')" :value="money(agreement.setup_fee_minor)" data-testid="agreement-setup-fee" />
    <SharedPropertyRow v-if="!withoutAmounts && flow.amount?.minor" :label="t(amountLabel)" data-testid="agreement-invoice-amount"><span class="font-semibold tabular-nums">{{ formatSubscriptionMoney(flow.amount, locale) }}</span></SharedPropertyRow>
    <SharedPropertyRow :label="t('subscription.agreement.term')" data-testid="agreement-term">
      <template v-if="'months' in term">{{ t('subscription.agreement.termMonths', { count: term.months }, term.months) }}</template>
      <template v-else>{{ t('subscription.agreement.termUntil', { date: riyadhDayText(term.until) }) }}</template>
    </SharedPropertyRow>
    <SharedPropertyRow v-if="day" :label="t(day.label)" :data-testid="day.id">{{ riyadhDayText(day.on) }}</SharedPropertyRow>
  </dl>
</template>
