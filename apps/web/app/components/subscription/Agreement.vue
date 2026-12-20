<script setup lang="ts">
import { firstInvoiceTotalMinor, type CustomerAgreement, type Money } from '@liwan/commercial-contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { humanizeId } from '@liwan/ui/app/utils/humanizeId'
import { agreementMoney, agreementStorageGb, agreementTerm, formatSubscriptionMoney, pendingStart } from '@/utils/subscription'

// What was agreed, as the tenant sees it: the applications, the capacity, the amount and its cycle, the term. The agreement in force also shows the
// next renewal; one waiting to start says when it starts and, for a first deal, the setup fee and the total of its first invoice; a change shows what
// is due only when its open order says so. Nothing of how it was priced. A converted agreement may hold no application or a storage that is not whole gigabytes: both are shown as they are.
const props = defineProps<{ agreement: CustomerAgreement; renewalAt: string | null; waiting?: boolean; firstDeal?: boolean; dueNow?: Money | null }>()
const { t, te, locale } = useI18n()
const appLabel = (app: string) => (te(`subscription.apps.${app}`) ? t(`subscription.apps.${app}`) : humanizeId(app))
const money = (minor: number) => formatSubscriptionMoney(agreementMoney(props.agreement, minor), locale.value)
const count = (n: number) => new Intl.NumberFormat(locale.value.startsWith('ar') ? 'ar-SA-u-nu-latn' : 'en-US').format(n)
const term = computed(() => agreementTerm(props.agreement))
const start = computed(() => pendingStart(props.agreement))
</script>
<template>
  <dl class="divide-y divide-default" data-slot="agreement" :data-status="agreement.status">
    <SharedPropertyRow v-if="waiting" :label="t('subscription.agreement.starts')" data-testid="agreement-starts">
      <template v-if="start === 'renewal' && renewalAt">{{ t('subscription.agreement.startsOnRenewal', { date: formatDate(renewalAt) }) }}</template>
      <template v-else>{{ t('subscription.agreement.startsAfterPayment') }}</template>
    </SharedPropertyRow>
    <SharedPropertyRow :label="t('subscription.agreement.apps')">
      <p v-if="!agreement.apps.length" class="text-muted" data-testid="agreement-no-apps">{{ t('subscription.agreement.noApps') }}</p>
      <ul v-else class="flex flex-wrap gap-2" data-testid="agreement-apps"><li v-for="app in agreement.apps" :key="app"><SharedStatusBadge tone="neutral" variant="subtle" :label="appLabel(app)" /></li></ul>
    </SharedPropertyRow>
    <SharedPropertyRow :label="t('subscription.agreement.users')" :value="count(agreement.users)" data-testid="agreement-users" />
    <SharedPropertyRow :label="t('subscription.agreement.storage')" :value="t('subscription.agreement.storageValue', { gb: count(agreementStorageGb(agreement)) })" data-testid="agreement-storage" />
    <SharedPropertyRow :label="t('subscription.agreement.branches')" :value="count(agreement.extra_branches)" data-testid="agreement-branches" />
    <SharedPropertyRow :label="t('subscription.agreement.amount')" data-testid="agreement-amount">
      <span class="tabular-nums">{{ money(agreement.recurring_minor) }}</span>
      <span class="text-muted"> · {{ t(`subscription.cadence.${agreement.cadence.unit}`, { count: agreement.cadence.count }) }}</span>
    </SharedPropertyRow>
    <SharedPropertyRow v-if="waiting && firstDeal && agreement.setup_fee_minor > 0" :label="t('subscription.agreement.setupFee')" :value="money(agreement.setup_fee_minor)" data-testid="agreement-setup-fee" />
    <SharedPropertyRow v-if="waiting && firstDeal" :label="t('subscription.agreement.firstInvoiceTotal')" data-testid="agreement-first-total"><span class="font-semibold tabular-nums">{{ money(firstInvoiceTotalMinor(agreement)) }}</span></SharedPropertyRow>
    <SharedPropertyRow v-if="waiting && dueNow" :label="t('subscription.agreement.dueNow')" data-testid="agreement-due-now"><span class="font-semibold tabular-nums">{{ formatSubscriptionMoney(dueNow, locale) }}</span></SharedPropertyRow>
    <SharedPropertyRow :label="t('subscription.agreement.term')" data-testid="agreement-term">
      <template v-if="'months' in term">{{ t('subscription.agreement.termMonths', { count: term.months }, term.months) }}</template>
      <template v-else>{{ t('subscription.agreement.termUntil', { date: formatDate(term.until) }) }}</template>
    </SharedPropertyRow>
    <SharedPropertyRow v-if="!waiting" :label="t('subscription.summary.renewal')" data-testid="agreement-renewal">
      <template v-if="renewalAt">{{ formatDate(renewalAt) }}</template>
    </SharedPropertyRow>
  </dl>
</template>
