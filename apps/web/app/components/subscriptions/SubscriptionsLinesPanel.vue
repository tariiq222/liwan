<script setup lang="ts">
import type { Subscription } from '@liwan/contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { formatCurrency } from '@/utils/formatCurrency'

// The lines of a subscription, read-only: each product with its quantity and the agreed price per unit for one cycle, the last
// free day of a trial when it has one, what it buys of the application (whole, the base only or the chosen modules), and what
// the lines come to for one cycle.
const props = defineProps<{ subscription: Pick<Subscription, 'lines' | 'currency' | 'amount' | 'cycle'> }>()
const { t, locale } = useI18n()
const money = (amount: number) => formatCurrency(amount, props.subscription.currency, locale.value)
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('subscriptions.record.lines')" data-testid="subscriptions-lines-panel">
    <ul class="flex flex-col divide-y divide-default">
      <li v-for="line in props.subscription.lines" :key="line.id" class="py-2" :data-testid="`subscriptions-record-line-${line.id}`">
        <div class="flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
          <div class="min-w-0 flex-1">
            <p class="text-sm font-medium text-highlighted">{{ line.product_name }}</p>
            <p class="text-xs text-muted">
              <bdi v-if="line.product_code" dir="ltr">{{ line.product_code }}</bdi> · <bdi dir="ltr" class="tabular-nums">{{ line.quantity }}</bdi> × <bdi dir="ltr" class="tabular-nums">{{ money(line.unit_price) }}</bdi>
            </p>
            <p v-if="line.free_until" class="text-xs text-muted">{{ t('subscriptions.record.freeUntil') }} <bdi dir="ltr" class="tabular-nums">{{ formatDate(line.free_until) }}</bdi></p>
            <p class="text-xs text-muted" :data-testid="`subscriptions-record-line-options-${line.id}`">
              <template v-if="!line.options">{{ t('subscriptions.record.wholeApplication') }}</template>
              <template v-else-if="line.options.length">{{ t('subscriptions.record.modules') }}: <template v-for="(option, index) in line.options" :key="option"><template v-if="index"> · </template><bdi dir="ltr">{{ option }}</bdi></template></template>
              <template v-else>{{ t('subscriptions.record.baseOnly') }}</template>
            </p>
          </div>
          <p class="text-end text-sm font-semibold text-highlighted"><bdi dir="ltr" class="tabular-nums">{{ money(line.quantity * line.unit_price) }}</bdi></p>
        </div>
      </li>
    </ul>
    <dl class="mt-3 flex flex-col gap-1 border-t border-default pt-3 text-sm tabular-nums">
      <div class="flex justify-between gap-4 font-semibold text-highlighted"><dt>{{ t('subscriptions.record.perCycle', { cycle: t(`subscriptions.cycle.${props.subscription.cycle}`) }) }}</dt><dd data-testid="subscriptions-amount"><bdi dir="ltr" class="tabular-nums">{{ money(props.subscription.amount) }}</bdi></dd></div>
    </dl>
  </SharedRecordSection>
</template>
