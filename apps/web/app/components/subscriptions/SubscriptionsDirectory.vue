<script setup lang="ts">
import type { SubscriptionSummary } from '@liwan/contracts'
import { SUBSCRIPTIONS_LIST_KEYS, SUBSCRIPTIONS_LIST_PATH, SUBSCRIPTIONS_PAGE_SIZE, SUBSCRIPTIONS_STATUS_FILTERS, parseSubscriptionsListQuery } from '@/composables/subscriptions/subscriptionsListParams'
import { useSubscriptionsList } from '@/composables/subscriptions/useSubscriptions'
import { listLocation, safeListReturnTo, useLastPageClamp, useRouteListFilters } from '@/composables/useRouteListFilters'
import SubscriptionsTable from './SubscriptionsTable.vue'

// The body of the subscriptions page: the filter bar (search by reference or customer, and the status), then the table in
// one card with its pager. The filters live in the URL query, so a record and the browser's Back return to the same list.
// `background` is the list behind the create panel: it reads its filters from the panel's returnTo. The page owns the
// SharedListPage shell.
const props = defineProps<{ background?: boolean }>()
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const { hydrated, filterQuery, search, update } = useRouteListFilters({ background: () => props.background, fallbackPath: () => SUBSCRIPTIONS_LIST_PATH, safeReturnTo: value => safeListReturnTo(SUBSCRIPTIONS_LIST_PATH, value) })

const state = computed(() => parseSubscriptionsListQuery(filterQuery.value))
const query = useSubscriptionsList(state)
const items = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / SUBSCRIPTIONS_PAGE_SIZE)))
useLastPageClamp({ page: () => state.value.page, total: () => query.data.value?.total, pageSize: SUBSCRIPTIONS_PAGE_SIZE })
const searching = computed(() => Boolean(state.value.q))
const backTo = computed(() => listLocation(SUBSCRIPTIONS_LIST_PATH, SUBSCRIPTIONS_LIST_KEYS, filterQuery.value, route.hash))
const recordTo = (subscription: SubscriptionSummary) => ({ path: `${SUBSCRIPTIONS_LIST_PATH}/${subscription.id}`, query: { returnTo: backTo.value } })

const statuses = computed(() => SUBSCRIPTIONS_STATUS_FILTERS.map(value => ({ value, label: t(`subscriptions.status.${value}`) })))
function setStatus(value: string | number) { void update({ status: value === 'all' ? undefined : String(value), page: undefined }) }
function clearFilters() { search.value = ''; void update({ q: undefined, page: undefined }) }
const emptyText = computed(() => t(searching.value || state.value.status ? 'app.noResults' : 'subscriptions.empty'))
</script>

<template>
  <SharedForbiddenState v-if="!can('subscriptions.read')" />
  <div v-else class="flex min-w-0 flex-col gap-4">
    <SharedListCard>
      <template #filters>
        <SharedFilterBar embedded class="w-full" :active-count="Number(searching)" :disabled="!hydrated" @clear="clearFilters">
          <template #search>
            <form @submit.prevent="update({ q: search.trim() || undefined, page: undefined })">
              <UInput v-model="search" class="w-full" icon="i-lucide-search" :placeholder="t('subscriptions.search')" :aria-label="t('subscriptions.search')" :disabled="!hydrated" data-testid="subscriptions-search" />
            </form>
          </template>
          <template #view>
            <SharedSegmentedControl data-testid="subscriptions-status-filter" :label="t('subscriptions.status.label')" :items="statuses" :model-value="state.status ?? 'all'" @update:model-value="setStatus" />
          </template>
        </SharedFilterBar>
      </template>
      <SharedPageState v-if="query.error.value && !query.data.value" :error="query.error.value" @retry="query.refetch()" />
      <SharedEmptyState v-else-if="!query.isPending.value && !items.length" class="m-(--liwan-card-pad-dense)" :title="emptyText">
        <template v-if="searching" #action><UButton color="neutral" variant="outline" size="sm" :disabled="!hydrated" :label="t('subscriptions.clear')" @click="clearFilters" /></template>
        <template v-else-if="can('subscriptions.manage') && !state.status" #action>
          <UButton :to="{ path: '/subscriptions/new', query: { returnTo: backTo } }" icon="i-lucide-plus" :disabled="!hydrated" :label="t('subscriptions.new')" data-testid="subscriptions-empty-new" />
        </template>
      </SharedEmptyState>
      <SubscriptionsTable v-else :rows="items" :loading="query.isPending.value" :error="null" :record-to="recordTo" @retry="query.refetch()" />
      <template v-if="query.data.value && items.length" #footer>
        <SharedListFooter :count-label="t('subscriptions.footer', { shown: items.length, total }, total)" :page="state.page" :pages="pages" :disabled="!hydrated || query.isFetching.value" @update:page="value => update({ page: value > 1 ? String(value) : undefined })" />
      </template>
    </SharedListCard>
  </div>
</template>
