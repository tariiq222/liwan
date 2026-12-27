<script setup lang="ts">
import type { SubscriptionLogRow } from '@liwan/contracts'
import { formatDate, formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { deliveryReasonLabel } from '@/composables/subscriptions/subscriptionsStatus'
import { SUBSCRIPTION_LOG_PAGE_SIZE, useSubscriptionLog } from '@/composables/subscriptions/useSubscriptions'

// The activity log of a subscription, newest first and paged: what happened (a status move, a date or line change, a payment, an
// alert), who or what did it (the seller, the timer, an invoice paid), the reason the seller gave and the old and new values.
// It is append only on the server; a write on the record refetches it.
const props = defineProps<{ subscriptionId: number }>()
const { t } = useI18n()
const hydrated = useHydrated()
const page = ref(1)
const query = useSubscriptionLog(() => props.subscriptionId, page)
const rows = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / SUBSCRIPTION_LOG_PAGE_SIZE)))
watch(() => props.subscriptionId, () => { page.value = 1 })

const stateLabel = (kind: SubscriptionLogRow['kind'], value: string | null): string => {
  if (!value) return '—'
  return kind === 'delivery' ? t(`subscriptions.delivery.${value}`, value) : t(`subscriptions.status.${value}`, value)
}

const change = (row: SubscriptionLogRow): string | null => {
  if (row.from_status || row.to_status) return `${stateLabel(row.kind, row.from_status)} → ${stateLabel(row.kind, row.to_status)}`
  if (row.old_date || row.new_date) return `${row.old_date ? formatDate(row.old_date) : '—'} → ${row.new_date ? formatDate(row.new_date) : '—'}`
  return null
}
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('subscriptions.record.log')" data-testid="subscriptions-log">
    <SharedPageState v-if="query.error.value && !query.data.value" :error="query.error.value" @retry="query.refetch()" />
    <p v-else-if="!query.isPending.value && !rows.length" class="text-sm text-muted">{{ t('subscriptions.log.empty') }}</p>
    <ul v-else class="divide-y divide-default">
      <li v-for="row in rows" :key="row.id" class="grid gap-1 py-3 first:pt-0 last:pb-0" :data-testid="`subscriptions-log-${row.id}`">
        <div class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
          <span class="font-semibold text-highlighted">{{ t(`subscriptions.log.kind.${row.kind}`) }}</span>
          <bdi v-if="change(row)" dir="ltr" class="text-sm tabular-nums text-default">{{ change(row) }}</bdi>
          <bdi dir="ltr" class="ms-auto text-xs tabular-nums text-muted">{{ formatDateTime(row.at) }}</bdi>
        </div>
        <p class="text-sm text-muted">{{ t(`subscriptions.log.trigger.${row.trigger}`) }}<template v-if="row.user"> · {{ row.user.name }}</template></p>
        <p v-if="row.detail" class="text-sm text-default">
          <template v-if="row.kind === 'delivery'">{{ deliveryReasonLabel(t, row.detail) }}</template>
          <bdi v-else dir="ltr">{{ row.detail }}</bdi>
        </p>
        <p v-if="row.reason" class="whitespace-pre-line text-sm text-default">{{ t('subscriptions.log.reason') }}: {{ row.reason }}</p>
      </li>
    </ul>
    <SharedListFooter v-if="pages > 1" class="mt-3" :count-label="t('subscriptions.log.footer', { shown: rows.length, total }, total)" :page="page" :pages="pages" :disabled="!hydrated || query.isFetching.value" @update:page="value => { page = value }" />
  </SharedRecordSection>
</template>
