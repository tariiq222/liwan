<script setup lang="ts">
import type { Customer, CustomerOwnerFilter } from '@liwan/contracts'
import { CUSTOMER_LIST_KEYS, CUSTOMER_PAGE_SIZE, CUSTOMERS_LIST_PATH, NO_OWNER, parseCustomerListQuery } from '@/composables/customers/customerListParams'
import { useCustomers } from '@/composables/customers/useCustomers'
import { useCustomerOwnerName } from '@/composables/customers/useCustomerOwnerName'
import { listLocation, safeListReturnTo, useLastPageClamp, useRouteListFilters } from '@/composables/useRouteListFilters'
import CustomerTable from './CustomerTable.vue'

// The body of the customers page: the filter bar (search, the responsible employee and the archived switch), then the table in one card with its
// pager. The filters live in the URL query, so a record and the browser's Back return to the same list. `background` is
// the list behind the create panel: it reads its filters from the panel's returnTo. The page owns the SharedListPage shell.
const props = defineProps<{ background?: boolean }>()
const emit = defineEmits<{ 'update:total': [value: number | undefined] }>()
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const { hydrated, filterQuery, search, update } = useRouteListFilters({ background: () => props.background, fallbackPath: () => CUSTOMERS_LIST_PATH, safeReturnTo: value => safeListReturnTo(CUSTOMERS_LIST_PATH, value) })

const state = computed(() => parseCustomerListQuery(filterQuery.value))
const query = useCustomers(state)
const items = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
// A placeholder keeps the previous filter's rows while the next page loads, so its total is not this list's count.
const kpiTotal = computed(() => (query.isPlaceholderData.value ? undefined : query.data.value?.total))
watch(kpiTotal, value => emit('update:total', value), { immediate: true })
const pages = computed(() => Math.max(1, Math.ceil(total.value / CUSTOMER_PAGE_SIZE)))
useLastPageClamp({ page: () => state.value.page, total: () => query.data.value?.total, pageSize: CUSTOMER_PAGE_SIZE })
const activeCount = computed(() => Number(Boolean(state.value.q)) + Number(state.value.owner !== null))
const backTo = computed(() => listLocation(CUSTOMERS_LIST_PATH, CUSTOMER_LIST_KEYS, filterQuery.value, route.hash))
const recordTo = (customer: Customer) => ({ path: `${CUSTOMERS_LIST_PATH}/${customer.id}`, query: { returnTo: backTo.value } })

const scopes = computed(() => [
  { value: 'active', label: t('customers.status.active') },
  { value: 'archived', label: t('customers.status.archived') },
])
function setScope(value: string | number) { void update({ archived: value === 'archived' ? '1' : undefined, page: undefined }) }
// One filter with two controls: an employee, or "nobody responsible"; choosing one replaces the other.
const ownerId = computed(() => (typeof state.value.owner === 'number' ? state.value.owner : null))
const knownOwners = computed(() => query.isPlaceholderData.value ? [] : items.value.flatMap(customer => (customer.owner ? [{ id: customer.owner.user_id, name: customer.owner.name }] : [])))
const { owners, pickerKey: ownerPickerKey } = useCustomerOwnerName(ownerId, knownOwners, () => can('customers.read'))
function setOwner(value: CustomerOwnerFilter | number[] | null) {
  const owner = typeof value === 'number' || value === NO_OWNER ? String(value) : undefined
  void update({ owner_id: owner, page: undefined })
}
function clearFilters() { search.value = ''; void update({ q: undefined, owner_id: undefined, page: undefined }) }
const emptyText = computed(() => t(activeCount.value ? 'app.noResults' : state.value.archived ? 'customers.emptyArchived' : 'customers.empty'))
</script>

<template>
  <SharedForbiddenState v-if="!can('customers.read')" />
  <div v-else class="flex min-w-0 flex-col gap-4">
    <SharedListCard>
      <template #filters>
        <SharedFilterBar embedded class="w-full" :active-count="activeCount" :disabled="!hydrated" @clear="clearFilters">
          <template #search>
            <form @submit.prevent="update({ q: search.trim() || undefined, page: undefined })">
              <UInput v-model="search" class="w-full" icon="i-lucide-search" :placeholder="t('customers.search')" :aria-label="t('customers.search')" :disabled="!hydrated" data-testid="customers-search" />
            </form>
          </template>
          <SharedPersonPicker :key="ownerPickerKey" class="w-full md:w-48" :model-value="ownerId" value-key="user_id" :known="owners" :placeholder="t('customers.anyOwner')" :aria-label="t('customers.owner')" :disabled="!hydrated" data-testid="customers-owner-filter" @update:model-value="setOwner" />
          <USwitch :model-value="state.owner === NO_OWNER" :label="t('customers.noOwner')" :disabled="!hydrated" data-testid="customers-no-owner-filter" @update:model-value="on => setOwner(on ? NO_OWNER : null)" />
          <template #view>
            <SharedSegmentedControl data-testid="customers-scope" :label="t('customers.columns.status')" :items="scopes" :model-value="state.archived ? 'archived' : 'active'" @update:model-value="setScope" />
          </template>
        </SharedFilterBar>
      </template>
      <SharedPageState v-if="query.error.value && !query.data.value" :error="query.error.value" @retry="query.refetch()" />
      <SharedEmptyState :icon="activeCount ? 'i-lucide-filter-x' : 'i-lucide-contact-round'" v-else-if="!query.isPending.value && !items.length" class="m-(--liwan-card-pad-dense)" :title="emptyText">
        <template v-if="activeCount" #action><UButton color="neutral" variant="outline" size="sm" :disabled="!hydrated" :label="t('customers.clear')" @click="clearFilters" /></template>
        <template v-else-if="!state.archived && can('customers.manage')" #action>
          <UButton size="sm" icon="i-lucide-plus" :disabled="!hydrated" :to="{ path: '/customers/new', query: { returnTo: backTo } }" :label="t('customers.new')" />
        </template>
      </SharedEmptyState>
      <CustomerTable v-else :rows="items" :loading="query.isPending.value" :error="null" :record-to="recordTo" @retry="query.refetch()" />
      <template v-if="query.data.value && items.length" #footer>
        <SharedListFooter :count-label="t('customers.footer', { shown: items.length, total }, total)" :page="state.page" :pages="pages" :disabled="!hydrated || query.isFetching.value" @update:page="value => update({ page: value > 1 ? String(value) : undefined })" />
      </template>
    </SharedListCard>
  </div>
</template>
