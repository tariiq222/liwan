<script setup lang="ts">
import type { Customer, Subscription } from '@liwan/contracts'
import type { PlatformSubscriptionState } from '@liwan/commercial-contracts/platform/read'
import { formatLiwanDate, formatLiwanDateTime } from '@liwan/ui/app/composables/calendarDate'
import { elapsedDays, ownerAt, ownershipSegments, journeyPresentation } from './customerJourneyModel'
import { useJourneyData } from './journeyData'
import { profileSourceStatus } from './profile'
import CustomerHistory from './CustomerHistory.vue'

const props = defineProps<{ customer: Customer; subscriptions: Subscription[]; states: PlatformSubscriptionState[]; partial: boolean; loading: boolean }>()
const { t, locale } = useI18n()
const { $api } = useApi()
const { can } = useAccess()
const hydrated = useHydrated()
const query = useJourneyData(() => props.customer, () => props.subscriptions, $api, can)
const loading = computed(() => props.loading || profileSourceStatus(query.access.value.customer, query.status.value, true).loading)
const view = computed(() => journeyPresentation(props.customer, props.subscriptions, props.states, query.snapshot.value, props.partial, can('platform_center.workspaces.read'), can('subscriptions.read')))
const milestones = computed(() => view.value.milestones.filter(row => {
  if (row.kind === 'crm_entry' || row.kind === 'demo') return can('crm.leads.read')
  if (row.kind === 'first_delivery') return can('subscriptions.read') && can('platform_center.workspaces.read')
  return can('subscriptions.read')
}))
const date = (at: string) => at.length === 10 ? formatLiwanDate(at) : formatLiwanDateTime(at)
const number = (days: number) => new Intl.NumberFormat(locale.value === 'ar' ? 'ar-u-nu-latn' : 'en', { maximumFractionDigits: 1 }).format(days)
const responsible = (at: string | null) => at ? ownerAt(at, view.value.owner, view.value.transitions, view.value.ownershipComplete)?.name : null
const previousAt = (index: number) => milestones.value.slice(0, index).reverse().find(row => row.at)?.at ?? null
const interval = (index: number) => elapsedDays(previousAt(index), milestones.value[index]?.at ?? null)
const allocation = (index: number) => ownershipSegments(previousAt(index), milestones.value[index]?.at ?? null, view.value.owner, view.value.transitions, view.value.ownershipComplete)
</script>

<template>
  <SharedRecordSection v-if="can('customers.read')" variant="panel" :title="t('platformCenterJourney.title')" :description="t('platformCenterJourney.description')">
    <p v-if="!props.loading && props.partial || query.snapshot.value?.failures.length || view.sources.some(source => !source.complete)" class="mb-3 text-sm text-muted" role="status">{{ t('platformCenterJourney.partial') }}</p>
    <p v-if="query.snapshot.value?.unavailable.length" class="mb-3 text-sm text-muted">{{ t('platformCenterJourney.unavailable') }}</p>
    <ol class="grid grid-cols-1 gap-(--liwan-gap-card) sm:grid-cols-2 xl:grid-cols-4">
      <li v-for="(milestone, index) in milestones" :key="milestone.kind" class="min-w-0">
        <SharedSubCard class="h-full">
          <h3 class="text-sm font-semibold text-highlighted">{{ t(`platformCenterJourney.milestones.${milestone.kind}`) }}</h3>
          <time v-if="milestone.at" :datetime="milestone.at" class="mt-2 block text-sm tabular-nums">{{ date(milestone.at) }}</time>
          <p v-else class="mt-2 text-sm text-muted">{{ t(loading ? 'platformCenterJourney.loading' : 'platformCenterJourney.unknownDate') }}</p>
          <p v-if="milestone.kind === 'demo'" class="mt-1 text-xs text-muted">{{ t('platformCenterJourney.demoUnknown') }}</p>
          <p v-if="milestone.at" class="mt-2 text-xs text-muted">{{ t('platformCenterJourney.responsible') }}: <bdi>{{ responsible(milestone.at) || t('platformCenterJourney.unknownOwner') }}</bdi></p>
          <template v-if="index > 0">
            <p class="mt-2 text-xs text-muted">{{ interval(index) === null ? t('platformCenterJourney.unknownInterval') : t('platformCenterJourney.elapsed', { days: number(interval(index)!) }) }}</p>
            <ul v-if="allocation(index).length" class="mt-1 space-y-1 text-xs text-muted">
              <li v-for="(segment, position) in allocation(index)" :key="position"><bdi>{{ segment.owner?.name || t('platformCenterJourney.unknownOwner') }}</bdi> · {{ t('platformCenterJourney.days', { days: number(segment.days) }) }}</li>
            </ul>
          </template>
        </SharedSubCard>
      </li>
    </ol>
    <UButton v-if="query.snapshot.value?.failures.length" class="mt-3" variant="ghost" :disabled="!hydrated || query.isFetching.value" :label="t('platformCenterJourney.retry')" @click="query.refetch()" />
  </SharedRecordSection>
  <CustomerHistory v-if="can('customers.read')" :customer-id="props.customer.id" :sources="view.sources" :loading="loading" :fetching="query.isFetching.value" :error="query.error.value" @retry="query.refetch()" />
</template>
