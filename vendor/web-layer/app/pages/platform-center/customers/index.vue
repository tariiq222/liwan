<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { CustomerListSchema, CustomerPatchSchema, CustomerSchema, type Customer } from '@liwan/contracts'
import type { TableColumn } from '@nuxt/ui'
import { CUSTOMERS_PATH, PROFILE_PAGE_SIZE, profileFilters, profileRecordTo } from '../../../components/platform-center/customers/profile'

const { t } = useI18n()
const route = useRoute()
const { can } = useAccess()
const { $api } = useApi()
const allowed = computed(() => can('platform_center.workspaces.read') && can('customers.read'))
const ownerSupported = 'owner' in CustomerSchema.shape && CustomerPatchSchema.safeParse({ owner_id: null }).success
const { hydrated, filterQuery, page, search, update } = useRouteListFilters({ fallbackPath: () => CUSTOMERS_PATH, safeReturnTo: value => safeListReturnTo(CUSTOMERS_PATH, value) })
const filters = computed(() => profileFilters(filterQuery.value, ownerSupported))
const query = useQuery({
  queryKey: computed(() => ['platform-center', 'customers', allowed.value, filters.value, page.value]),
  enabled: allowed,
  queryFn: ({ signal }) => $api('/api/v1/customers', { query: { ...filters.value, archived: filters.value.archived ? 'true' : undefined, limit: PROFILE_PAGE_SIZE, offset: (page.value - 1) * PROFILE_PAGE_SIZE }, schema: CustomerListSchema, signal }),
})
const data = computed(() => allowed.value ? query.data.value : undefined)
const rows = computed(() => data.value?.items ?? [])
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total ?? 0) / PROFILE_PAGE_SIZE)))
useLastPageClamp({ page: () => page.value, total: () => data.value?.total, pageSize: PROFILE_PAGE_SIZE })
const activeCount = computed(() => Number(Boolean(filters.value.q)) + Number(Boolean(filters.value.owner_id)) + Number(Boolean(filters.value.archived)))
const rowTo = (customer: Customer) => profileRecordTo(customer.id, route.fullPath)
const customerName = (customer: Customer) => customer.erased ? t('platformCenterCustomers.erased') : customer.name
const columns = computed<TableColumn<Customer>[]>(() => [
  { accessorKey: 'name', header: t('platformCenterCustomers.name'), meta: { title: true } },
  { accessorKey: 'email', header: t('platformCenterCustomers.email') },
  { accessorKey: 'phone', header: t('platformCenterCustomers.phone') },
  { accessorKey: 'active', header: t('platformCenterCustomers.status') },
])
function clear() { search.value = ''; void update({ q: undefined, owner: undefined, archived: undefined, page: undefined }) }
function setOwner(value: number | number[] | null) { void update({ owner: typeof value === 'number' ? String(value) : undefined, page: undefined }) }
</script>

<template>
  <SharedListPage :title="t('platformCenterCustomers.title')">
    <SharedForbiddenState v-if="!allowed" />
    <SharedListCard v-else>
      <template #filters>
        <SharedFilterBar embedded :active-count="activeCount" :disabled="!hydrated" @clear="clear">
          <template #search><UInput v-model="search" icon="i-lucide-search" :maxlength="100" :placeholder="t('platformCenterCustomers.search')" :aria-label="t('platformCenterCustomers.search')" :disabled="!hydrated" /></template>
          <template v-if="ownerSupported">
            <SharedPersonPicker :model-value="typeof filters.owner_id === 'number' ? filters.owner_id : null" value-key="user_id" :placeholder="t('platformCenterCustomers.owner')" :aria-label="t('platformCenterCustomers.owner')" :disabled="!hydrated" @update:model-value="setOwner" />
            <UCheckbox :model-value="filters.owner_id === 'none'" :label="t('platformCenterCustomers.unassigned')" :disabled="!hydrated" @update:model-value="value => update({ owner: value ? 'none' : undefined, page: undefined })" />
          </template>
          <UCheckbox :model-value="Boolean(filters.archived)" :label="t('platformCenterCustomers.archived')" :disabled="!hydrated" @update:model-value="value => update({ archived: value ? '1' : undefined, page: undefined })" />
        </SharedFilterBar>
      </template>
      <SharedDataTable bare :rows="rows" :columns="columns" row-key="id" :row-to="rowTo" :loading="query.isPending.value" :error="query.error.value" :empty-text="t('platformCenterCustomers.empty')" :caption="t('platformCenterCustomers.title')" @retry="query.refetch()">
        <template #name-cell="{ row }">{{ customerName(row.original) }}</template>
        <template #active-cell="{ row }"><SharedStatusBadge :tone="row.original.active ? 'success' : 'neutral'" :label="t(`platformCenterCustomers.${row.original.active ? 'active' : 'archived'}`)" /></template>
        <template #mobile-row="{ row }">
          <div class="flex items-start justify-between gap-3"><NuxtLink :to="rowTo(row)" class="min-w-0 truncate font-semibold text-highlighted hover:underline">{{ customerName(row) }}</NuxtLink><SharedStatusBadge :tone="row.active ? 'success' : 'neutral'" :label="t(`platformCenterCustomers.${row.active ? 'active' : 'archived'}`)" /></div>
          <dl class="mt-3 grid gap-2 text-sm"><div><dt class="text-muted">{{ t('platformCenterCustomers.email') }}</dt><dd><bdi>{{ row.email ?? t('platformCenterCustomers.unknown') }}</bdi></dd></div><div><dt class="text-muted">{{ t('platformCenterCustomers.phone') }}</dt><dd><bdi>{{ row.phone ?? t('platformCenterCustomers.unknown') }}</bdi></dd></div></dl>
        </template>
      </SharedDataTable>
      <template v-if="data && rows.length" #footer><SharedListFooter :count-label="t('platformCenter.common.total', { total: data.total })" :page="page" :pages="pages" :disabled="query.isFetching.value" @update:page="value => update({ page: value > 1 ? String(value) : undefined })" /></template>
    </SharedListCard>
  </SharedListPage>
</template>
