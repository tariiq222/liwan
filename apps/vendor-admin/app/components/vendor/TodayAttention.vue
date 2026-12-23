<script setup lang="ts">
import { ATTENTION_LIMIT, type Attention } from '@liwan/commercial-contracts'
import type { KpiTile } from '@liwan/ui/app/utils/kpiTile'
import { isNotAvailable } from '@/utils/vendorSubscriptions'
// What needs the vendor today, across all customers, on the console's home page.
const { t } = useI18n()
const { request } = useVendorApi()
const { data, error, pending, refresh } = await useAsyncData('vendor:attention', () => request<Attention>('commercial/attention'))
// A route that is not deployed yet is expected; any other failure is shown with a retry.
const notAvailable = computed(() => isNotAvailable(error.value))
const now = new Date()
// The commercial counts of the same answer; `past_due` is null for a caller without billing access, and only setup required has a list filter to open.
const tiles = computed<KpiTile[]>(() => {
  const c = data.value?.counts
  if (!c) return []
  const tile = (id: string, value: number): KpiTile => ({ id, label: t(`vendor.today.status.${id}`), value })
  return [
    tile('subscriptionsActive', c.subscriptions_active),
    tile('subscriptionsPending', c.subscriptions_pending),
    ...(c.past_due === null ? [] : [tile('pastDue', c.past_due)]),
    tile('stalled', c.stalled),
    { ...tile('setupRequired', c.setup_required), to: '/customers?state=setup_required', clearTo: '/customers' },
    tile('renewals', c.renewals),
  ]
})
</script>
<template>
  <section data-testid="today-attention" aria-labelledby="today-attention-title" class="space-y-3">
    <h2 id="today-attention-title" class="text-lg font-semibold">{{ t('vendor.today.attentionTitle') }}</h2>
    <p v-if="notAvailable" class="text-sm text-warning">{{ t('vendor.today.attentionUnavailable') }}</p>
    <SharedPageState v-else :loading="pending && !data" :error="error" @retry="refresh">
      <SharedEmptyState v-if="!data?.items.length" :title="t('vendor.today.nothing')" :description="t('vendor.today.nothingHint')" data-testid="today-empty">
        <template #icon><UIcon name="i-lucide-circle-check" class="size-8" /></template>
      </SharedEmptyState>
      <template v-else>
        <VendorAttentionList :items="data.items" :now="now" />
        <p v-if="data.total > data.items.length" class="text-sm text-muted">{{ t('vendor.today.moreItems', { shown: ATTENTION_LIMIT, total: data.total }) }}</p>
      </template>
      <SharedKpiStrip v-if="tiles.length" :tiles="tiles" :label="t('vendor.today.statusTitle')" />
    </SharedPageState>
  </section>
</template>
