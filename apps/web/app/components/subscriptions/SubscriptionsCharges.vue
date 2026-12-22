<script setup lang="ts">
import type { Subscription } from '@liwan/contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { formatCurrency } from '@/utils/formatCurrency'
import { CHARGE_STANDING_TONE, chargeStanding } from '@/composables/subscriptions/subscriptionsStatus'

// The charges of a subscription, one per billed period: its dates, the lines it billed, the invoice that asked for it and how
// it was settled. A charge exists once its invoice is reported or it is settled by hand; the next period is not listed before.
const props = defineProps<{ subscription: Pick<Subscription, 'charges' | 'currency'> }>()
const { t, locale } = useI18n()
const money = (amount: number) => formatCurrency(amount, props.subscription.currency, locale.value)
const total = (lines: Subscription['charges'][number]['lines']) => lines.reduce((sum, line) => sum + line.quantity * line.unit_price, 0)
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('subscriptions.record.charges')" data-testid="subscriptions-charges">
    <p v-if="!props.subscription.charges.length" class="text-sm text-muted" data-testid="subscriptions-charges-empty">{{ t('subscriptions.charges.empty') }}</p>
    <ul v-else class="divide-y divide-default">
      <li v-for="charge in props.subscription.charges" :key="charge.id" class="grid gap-1 py-3 first:pt-0 last:pb-0" :data-testid="`subscriptions-charge-${charge.id}`">
        <div class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
          <span class="font-semibold text-highlighted"><bdi dir="ltr" class="tabular-nums">{{ formatDate(charge.period_start) }} - {{ formatDate(charge.period_end) }}</bdi></span>
          <SharedStatusBadge :tone="CHARGE_STANDING_TONE[chargeStanding(charge)]" :label="t(`subscriptions.charges.standing.${chargeStanding(charge)}`)" size="sm" data-testid="subscriptions-charge-standing" />
          <bdi dir="ltr" class="ms-auto font-semibold tabular-nums text-highlighted">{{ money(total(charge.lines)) }}</bdi>
        </div>
        <p class="flex flex-wrap gap-x-3 text-sm text-muted">
          <span>{{ t('subscriptions.charges.dueOn') }} <bdi dir="ltr" class="tabular-nums">{{ formatDate(charge.due_on) }}</bdi></span>
          <span v-if="charge.invoice_id">{{ t('subscriptions.charges.invoice') }} <bdi dir="ltr" class="tabular-nums">#{{ charge.invoice_id }}</bdi><template v-if="charge.invoiced_on"> ({{ t('subscriptions.charges.invoicedOn') }} <bdi dir="ltr" class="tabular-nums">{{ formatDate(charge.invoiced_on) }}</bdi>)</template></span>
          <span v-if="charge.settled_on">{{ t('subscriptions.charges.settledOn') }} <bdi dir="ltr" class="tabular-nums">{{ formatDate(charge.settled_on) }}</bdi></span>
          <span v-if="charge.refunded_on">{{ t('subscriptions.charges.refundedOn') }} <bdi dir="ltr" class="tabular-nums">{{ formatDate(charge.refunded_on) }}</bdi></span>
        </p>
        <p class="text-xs text-muted">
          <template v-for="(line, index) in charge.lines" :key="index"><template v-if="index">, </template><bdi dir="ltr">{{ line.product_code ?? '—' }} × {{ line.quantity }}</bdi></template>
        </p>
      </li>
    </ul>
  </SharedRecordSection>
</template>
