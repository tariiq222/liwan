<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { CustomerSchema, SubscriptionListSchema, SubscriptionSchema, type FinanceInvoice, type Subscription } from '@liwan/contracts'
import { platformSubscriptionStateSchema, type PlatformSubscriptionState } from '@liwan/commercial-contracts/platform/read'
import { formatLiwanDate } from '@liwan/ui/app/composables/calendarDate'
import CustomerInvoices from './CustomerInvoices.vue'
import CustomerJourney from './CustomerJourney.vue'
import CustomerModules from './CustomerModules.vue'
import CustomerOwner from './CustomerOwner.vue'
import SupportVisitAction from '../support/SupportVisitAction.vue'
import { customerSupportWorkspace } from '../../../utils/supportNavigation'
import { profileDeliveryConfirmed, profileMetrics, profileSourceStatus } from './profile'
import { profileAuthorizationError, profileAwaitDelivery, profileInvoiceCatchup, profileInvoiceQueryKey, profileReadBatches, profileReadPages, type ProfileSource } from './profileData'

const props = defineProps<{ customerId: number; backTo: string }>()
const { t } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const { $api } = useApi()
const queryClient = useQueryClient()
const requestFetch = useRequestFetch()
const hydrated = useHydrated()
const lifetime = new AbortController()
onBeforeUnmount(() => lifetime.abort())
const customerQuery = useQuery({
  queryKey: ['platform-center', 'customer-profile', props.customerId],
  queryFn: async ({ signal }) => {
    const customer = await $api(`/api/v1/customers/${props.customerId}`, { schema: CustomerSchema, signal })
    if (customer.id !== props.customerId) throw new Error(t('platformCenterCustomers.sourceMismatch'))
    return customer
  },
})
const customer = computed(() => customerQuery.error.value ? null : customerQuery.data.value ?? null)
const subscriptionsAllowed = computed(() => can('subscriptions.read'))
const stateAllowed = computed(() => can('platform_center.workspaces.read'))
const subscriptionsEnabled = computed(() => Boolean(customer.value) && subscriptionsAllowed.value)
const subscriptionQuery = useQuery({
  queryKey: computed(() => ['platform-center', 'customer-subscriptions', props.customerId, subscriptionsAllowed.value]),
  enabled: subscriptionsEnabled,
  queryFn: async ({ signal }): Promise<ProfileSource<Subscription>> => {
    const source = await profileReadPages((path, query) => $api(path, { query, signal }), '/api/v1/subscriptions', SubscriptionListSchema, { customer_id: props.customerId }, props.customerId, row => row.customer.id)
    const items: Subscription[] = []
    let error: unknown = source.error
    for (const summary of source.items) {
      try {
        const detail = await $api(`/api/v1/subscriptions/${summary.id}`, { schema: SubscriptionSchema, signal })
        if (detail.id !== summary.id || detail.customer.id !== props.customerId) throw new Error(t('platformCenterCustomers.sourceMismatch'))
        items.push(detail)
      } catch (failure) {
        const status = (failure as { status?: number }).status
        if (status === 401 || status === 403 || signal.aborted) throw failure
        error = failure
      }
    }
    return { items, complete: source.complete && items.length === source.items.length, error }
  },
})
const subscriptions = computed(() => subscriptionsAllowed.value && !subscriptionQuery.error.value ? subscriptionQuery.data.value?.items ?? [] : [])
const subscriptionsComplete = computed(() => subscriptionsAllowed.value && !subscriptionQuery.error.value && Boolean(subscriptionQuery.data.value?.complete))
const subscriptionRead = computed(() => profileSourceStatus(subscriptionsEnabled.value, subscriptionQuery.status.value, subscriptionQuery.data.value?.complete))
const stateEnabled = computed(() => stateAllowed.value && subscriptionsAllowed.value && subscriptions.value.length > 0)
const stateQuery = useQuery({
  queryKey: computed(() => ['platform-center', 'customer-subscription-states', props.customerId, stateAllowed.value, subscriptions.value.map(row => [row.id, row.revision, row.lines])]),
  enabled: stateEnabled,
  retry: false,
  queryFn: async ({ signal: querySignal }) => {
    const signal = AbortSignal.any([querySignal, lifetime.signal])
    const identity = JSON.stringify([me.value?.id, me.value?.company.id, props.customerId])
    const results = await profileReadBatches(subscriptions.value, async subscription => {
      const captured = JSON.stringify(subscription)
      return profileAwaitDelivery(async () => {
        const state = platformSubscriptionStateSchema.parse(await requestFetch(`/api/platform-center/subscriptions/${subscription.id}/state`, { signal, timeout: 4000 }))
        if (state.subscription_id !== subscription.id) throw new Error(t('platformCenterCustomers.sourceMismatch'))
        return state
      }, state => profileDeliveryConfirmed(subscription, state), signal, () => stateEnabled.value && identity === JSON.stringify([me.value?.id, me.value?.company.id, props.customerId]) && subscriptions.value.some(row => row.id === subscription.id && JSON.stringify(row) === captured))
    })
    const refused = results.find(result => result.status === 'rejected' && profileAuthorizationError(result.reason))
    if (refused?.status === 'rejected') throw refused.reason
    return { items: results.flatMap(result => result.status === 'fulfilled' && subscriptions.value.some(row => row.id === result.value.state.subscription_id && row.revision === result.value.state.revision) ? [result.value.state] : []), complete: results.every(result => result.status === 'fulfilled' && result.value.confirmed) }
  },
})
const states = computed<PlatformSubscriptionState[]>(() => stateAllowed.value && subscriptionsAllowed.value && !stateQuery.error.value ? stateQuery.data.value?.items ?? [] : [])
const stateRead = computed(() => profileSourceStatus(stateEnabled.value, stateQuery.status.value, stateQuery.data.value?.complete))
const signedPartial = computed(() => stateRead.value.partial || stateEnabled.value && stateQuery.status.value === 'success' && states.value.some(state => !state.mapping_available))
const sourcesLoading = computed(() => subscriptionRead.value.loading || stateRead.value.loading)
const sourcesPartial = computed(() => subscriptionRead.value.partial || signedPartial.value)
const invoiceSource = ref<ProfileSource<FinanceInvoice> | null>(null)
const metrics = computed(() => profileMetrics(subscriptions.value, states.value, subscriptionsComplete.value, can('finance.invoices.read') ? invoiceSource.value?.items ?? [] : [], can('finance.invoices.read') && Boolean(invoiceSource.value?.complete)))
const unknown = computed(() => t('platformCenterCustomers.unknown'))
const metricRows = computed(() => [
  { allowed: subscriptionsAllowed.value && stateAllowed.value, key: 'users', icon: 'i-lucide-users' as const, value: metrics.value.users === undefined ? unknown.value : t('platformCenterCustomers.usersOfLimit', { used: metrics.value.users, limit: metrics.value.limit === null ? t('platformCenterCustomers.unlimited') : metrics.value.limit }) },
  { allowed: subscriptionsAllowed.value && stateAllowed.value, key: 'applications', icon: 'i-lucide-blocks' as const, value: metrics.value.applications ?? unknown.value },
  { allowed: subscriptionsAllowed.value, key: 'nextInvoice', icon: 'i-lucide-calendar-clock' as const, value: metrics.value.nextInvoice === undefined ? unknown.value : metrics.value.nextInvoice === null ? t('platformCenterCustomers.noneDue') : formatLiwanDate(metrics.value.nextInvoice) },
  { allowed: can('finance.invoices.read'), key: 'unpaid', icon: 'i-lucide-receipt' as const, value: metrics.value.unpaid ?? unknown.value },
].filter(metric => metric.allowed))
const since = computed(() => customer.value && 'created_at' in customer.value && typeof customer.value.created_at === 'string' ? formatLiwanDate(customer.value.created_at) : unknown.value)
// The read API's host is the shared registry's customer hostname, not inventory_target (infrastructure).
const workspaceAddresses = computed(() => [...new Set(states.value.map(state => state.workspace?.host).filter((host): host is string => Boolean(host)))])
const title = computed(() => customer.value ? customer.value.erased ? t('platformCenterCustomers.erased') : customer.value.name : t('platformCenterCustomers.record'))
const supportCurrent = computed(() => customerQuery.status.value === 'success' && !customerQuery.isFetching.value
  && subscriptionsComplete.value && !subscriptionQuery.isFetching.value
  && stateQuery.status.value === 'success' && !stateQuery.isFetching.value)
function supportWorkspace(subscription: Subscription) { return customer.value ? customerSupportWorkspace(customer.value, subscription, stateFor(subscription)) : null }
function stateFor(subscription: Subscription) { return states.value.find(state => state.subscription_id === subscription.id && state.revision === subscription.revision) ?? null }
async function refreshSubscriptions() { await subscriptionQuery.refetch(); return stateQuery.refetch() }
let invoiceCatchup: AbortController | null = null
watch(() => JSON.stringify([me.value?.id, me.value?.company.id, props.customerId, can('finance.invoices.read')]), () => invoiceCatchup?.abort())
async function savedSubscription() {
  invoiceCatchup?.abort()
  const catchup = new AbortController()
  invoiceCatchup = catchup
  const signal = AbortSignal.any([lifetime.signal, catchup.signal])
  const identity = JSON.stringify([me.value?.id, me.value?.company.id, props.customerId])
  const queryKey = profileInvoiceQueryKey(props.customerId)
  const current = () => !signal.aborted && can('finance.invoices.read') && Boolean(customer.value) && identity === JSON.stringify([me.value?.id, me.value?.company.id, props.customerId])
  const refreshInvoices = () => queryClient.refetchQueries({ queryKey, exact: true, type: 'active' }, { throwOnError: true })
  void profileInvoiceCatchup(refreshInvoices, current, signal)
  const result = await refreshSubscriptions()
  if (result.data?.complete && !result.error) await profileInvoiceCatchup(refreshInvoices, current, signal, undefined, [0])
}
</script>

<template>
  <SharedRecordPage :title="title" :back-to="backTo" :back-label="t('platformCenterCustomers.title')" :loading="customerQuery.isPending.value" :error="customerQuery.error.value" aside-first @retry="customerQuery.refetch()">
    <template v-if="customer" #tags><SharedStatusBadge :tone="customer.active ? 'success' : 'neutral'" :label="t(`platformCenterCustomers.${customer.active ? 'active' : 'archived'}`)" /></template>
    <template v-if="customer" #summary>
      <div class="space-y-(--liwan-gap-card)">
        <div class="flex flex-wrap items-start justify-between gap-3 text-sm">
          <div class="flex flex-wrap gap-x-6 gap-y-2"><span><span class="text-muted">{{ t('platformCenterCustomers.since') }}: </span>{{ since }}</span><span><span class="text-muted">{{ t('platformCenterCustomers.subdomain') }}: </span><bdi v-if="workspaceAddresses.length">{{ workspaceAddresses.join(' · ') }}</bdi><span v-else>{{ unknown }}</span></span></div>
          <CustomerOwner :customer="customer" @saved="customerQuery.refetch()" />
        </div>
        <section v-if="metricRows.length" class="liwan-kpi-grid" :aria-label="t('states.metrics')"><SharedMetricTile v-for="metric in metricRows" :key="metric.key" density="compact" :icon="metric.icon" :label="t(`platformCenterCustomers.metrics.${metric.key}`)" :value="metric.value" value-dir="ltr" /></section>
      </div>
    </template>
    <template v-if="customer" #aside>
      <SharedPropertiesPanel :title="t('platformCenterCustomers.identity')" class="lg:[&_[data-slot=property-row]]:grid-cols-1! lg:[&_[data-slot=property-row]]:gap-1!">
        <SharedPropertyRow :label="t('platformCenterCustomers.email')"><bdi v-if="customer.email" dir="ltr">{{ customer.email }}</bdi></SharedPropertyRow>
        <SharedPropertyRow :label="t('platformCenterCustomers.phone')"><bdi v-if="customer.phone" dir="ltr">{{ customer.phone }}</bdi></SharedPropertyRow>
        <SharedPropertyRow :label="t('platformCenterCustomers.legalName')" :value="customer.legal_name" />
        <SharedPropertyRow :label="t('platformCenterCustomers.taxNumber')"><bdi v-if="customer.tax_number" dir="ltr">{{ customer.tax_number }}</bdi></SharedPropertyRow>
        <SharedPropertyRow :label="t('platformCenterCustomers.registration')"><bdi v-if="customer.commercial_registration" dir="ltr">{{ customer.commercial_registration }}</bdi></SharedPropertyRow>
        <SharedPropertyRow :label="t('platformCenterCustomers.address')" :value="[customer.address.street, customer.address.street2, customer.address.city, customer.address.zip, customer.address.country?.name].filter(Boolean).join(' · ') || null" />
      </SharedPropertiesPanel>
    </template>
    <template v-if="customer">
      <SharedRecordSection v-if="subscriptionsAllowed" :title="t('platformCenterCustomers.subscriptions')">
        <SharedPageState :loading="subscriptionRead.loading" :error="subscriptionQuery.error.value" :empty="subscriptionsComplete && !subscriptions.length" :empty-text="t('platformCenterCustomers.noSubscriptions')" @retry="subscriptionQuery.refetch()">
          <div class="space-y-4">
            <UAlert v-if="stateQuery.isFetching.value" color="info" variant="soft" :title="t('platformCenterCustomers.deliveryPending')" />
            <UAlert v-if="sourcesPartial" color="warning" variant="soft" :title="t('platformCenterCustomers.partial')" :description="t('platformCenterCustomers.partialDescription')"><template #actions><UButton color="neutral" variant="outline" :label="t('platformCenterCustomers.refresh')" :loading="subscriptionQuery.isFetching.value || stateQuery.isFetching.value" :disabled="!hydrated" @click="refreshSubscriptions" /></template></UAlert>
            <div v-for="subscription in subscriptions" :key="subscription.id" class="space-y-3">
              <div class="flex flex-wrap items-center justify-between gap-2"><h3 class="font-semibold text-highlighted"><bdi>{{ subscription.reference }}</bdi></h3><SupportVisitAction :workspace="supportWorkspace(subscription)" :current="supportCurrent" /></div>
              <SharedPropertiesPanel :title="t('platformCenterCustomers.subscriptionDetails')"><SharedPropertyRow :label="t('platformCenterCustomers.cycle')" :value="t(`platformCenterCustomers.cycles.${subscription.cycle}`)" /><SharedPropertyRow :label="t('platformCenterCustomers.workspace')"><bdi class="break-all">{{ subscription.workspace_url ?? stateFor(subscription)?.workspace?.host ?? unknown }}</bdi></SharedPropertyRow><SharedPropertyRow :label="t('platformCenterCustomers.renewal')" :value="subscription.renewal_date ? formatLiwanDate(subscription.renewal_date) : null" /></SharedPropertiesPanel>
              <CustomerModules :subscription="subscription" :state="stateFor(subscription)" :pending="stateQuery.isFetching.value" @saved="savedSubscription" />
            </div>
          </div>
        </SharedPageState>
      </SharedRecordSection>
      <CustomerInvoices :customer-id="customerId" @invoices="invoiceSource = $event" />
      <CustomerJourney :customer="customer" :subscriptions="subscriptions" :states="states" :loading="sourcesLoading" :partial="subscriptionsAllowed && (!subscriptionsComplete || stateRead.loading || signedPartial)" />
    </template>
  </SharedRecordPage>
</template>
