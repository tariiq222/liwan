<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { LeadListItem } from '@liwan/commercial-contracts'
import { LEAD_PAGE_SIZE, LEAD_SOURCE_FILTERS, LEAD_STATUS_FILTERS, isLeadSourceFilter, isLeadStatusFilter, leadAssigneeFilter, leadCustomerFilter, leadListQuery, leadSourceBadge, leadStatusBadge } from '@/utils/vendorLeads'
import { formatBusinessDate } from '@/utils/vendorTime'
import { useVendorLeads } from '@/composables/useVendorLeads'
definePageMeta({ capability: 'vendor.leads.manage' })
const { t } = useI18n(); const route = useRoute(); const router = useRouter(); const hydrated = useHydrated(); const api = useVendorLeads()
const q = computed(() => (typeof route.query.q === 'string' ? route.query.q : ''))
const status = computed(() => (isLeadStatusFilter(route.query.status) ? route.query.status : 'all'))
const assignee = computed(() => leadAssigneeFilter(route.query.assignee))
const source = computed(() => (isLeadSourceFilter(route.query.source) ? route.query.source : 'all'))
// Set from a link on a customer's lead: every request of one customer.
const customer = computed(() => leadCustomerFilter(route.query.customer_id))
const page = computed(() => Math.max(1, Number(route.query.page ?? 1) || 1))
function patch(change: Record<string, unknown>) { void router.replace({ path: '/leads', query: { ...route.query, page: undefined, ...change } }) }
const { data, error, pending, refresh } = await useAsyncData(() => `vendor:leads:${q.value}:${status.value}:${assignee.value}:${source.value}:${customer.value}:${page.value}`, () => api.list(leadListQuery({ q: q.value, status: status.value, assignee: assignee.value, source: source.value, customer: customer.value, page: page.value })), { watch: [q, status, assignee, source, customer, page] })
const { data: assignees, error: assigneesError, refresh: refreshAssignees } = await useAsyncData('vendor:leads:assignee-filter', () => api.assignees('filter'))
// The field keeps what is typed; the URL (the source of the filter) follows after a pause so each keystroke does not refetch.
const search = ref(q.value)
watch(q, value => { search.value = value })
const patchSearch = useDebounceFn(() => patch({ q: search.value || undefined }), 300)
const items = computed<LeadListItem[]>(() => data.value?.items ?? [])
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total ?? 0) / LEAD_PAGE_SIZE)))
const statusItems = computed(() => LEAD_STATUS_FILTERS.map(value => ({ value, label: t(`vendor.leads.filter.${value}`) })))
const sourceItems = computed(() => LEAD_SOURCE_FILTERS.map(value => ({ value, label: t(`vendor.leads.filter.source.${value}`) })))
const customerLabel = computed(() => items.value[0]?.customer?.name ?? t('vendor.leads.filter.customer'))
const assigneeItems = computed(() => [
  { value: 'all', label: t('vendor.leads.filter.allAssignees') },
  { value: 'unassigned', label: t('vendor.leads.unassigned') },
  ...(assignees.value?.items ?? []).map(a => ({ value: String(a.id), label: a.display_name })),
])
const assigneeLabel = computed(() => assigneeItems.value.find(item => item.value === assignee.value)?.label ?? assignee.value)
const to = (lead: LeadListItem) => ({ path: `/leads/${encodeURIComponent(lead.id)}`, query: { returnTo: route.fullPath } })
const date = (value: string) => formatBusinessDate(value)
const badge = (lead: LeadListItem) => leadStatusBadge(lead.status)
const sourceBadge = (lead: LeadListItem) => leadSourceBadge(lead.source)
const filtered = computed(() => Boolean(q.value) || status.value !== 'all' || Boolean(assignee.value) || source.value !== 'all' || Boolean(customer.value))

const columns = computed<TableColumn<LeadListItem>[]>(() => [
  { id: 'name', header: t('vendor.leads.columns.name'), meta: { class: { th: 'min-w-48 w-[28%]', td: 'max-w-0' } } },
  { id: 'source', header: t('vendor.leads.columns.source'), meta: { class: { th: 'w-36', td: 'w-36 whitespace-nowrap' } } },
  { id: 'company', header: t('vendor.leads.columns.company'), meta: { class: { th: 'min-w-40', td: 'max-w-0' } } },
  { id: 'users', header: t('vendor.leads.columns.users'), meta: { class: { th: 'w-24', td: 'w-24 whitespace-nowrap' } } },
  { id: 'status', header: t('vendor.common.status'), meta: { class: { th: 'w-36', td: 'w-36 whitespace-nowrap' } } },
  { id: 'assignee', header: t('vendor.leads.columns.assignee'), meta: { class: { th: 'w-40', td: 'w-40' } } },
  { id: 'received', header: t('vendor.leads.columns.received'), meta: { class: { th: 'w-36', td: 'w-36 whitespace-nowrap' } } },
])
</script>
<template>
<SharedListPage :title="t('vendor.leads.title')">

<template #filters><SharedFilterBar :active-count="Number(Boolean(q)) + Number(status !== 'all') + Number(Boolean(assignee)) + Number(source !== 'all') + Number(Boolean(customer))" @clear="router.replace('/leads')">
      <template #search><UInput v-model="search" :aria-label="t('vendor.leads.search')" :placeholder="t('vendor.leads.search')" icon="i-lucide-search" :disabled="!hydrated" @update:model-value="patchSearch()" /></template>
      <SharedFilterChoice :label="t('vendor.common.status')" :model-value="status" :items="statusItems" :disabled="!hydrated" @update:model-value="patch({ status: $event && $event !== 'all' ? $event : undefined })" />
      <SharedFilterChoice :label="t('vendor.leads.columns.source')" :model-value="source" :items="sourceItems" :disabled="!hydrated" @update:model-value="patch({ source: $event && $event !== 'all' ? $event : undefined })" />
      <SharedFilterChoice :label="t('vendor.leads.columns.assignee')" :model-value="assignee || 'all'" :items="assigneeItems" :disabled="!hydrated" @update:model-value="patch({ assignee: $event && $event !== 'all' ? $event : undefined })" />
      <UAlert v-if="assigneesError" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="t('vendor.leads.assigneesLoadFailed')" :actions="[{ label: t('vendor.leads.retry'), onClick: () => refreshAssignees() }]" data-testid="lead-assignees-error" />
      <template #active>
        <SharedFilterChip v-if="q" :label="q" @remove="patch({ q: undefined })" />
        <SharedFilterChip v-if="status !== 'all'" :label="t(`vendor.leads.filter.${status}`)" @remove="patch({ status: undefined })" />
        <SharedFilterChip v-if="assignee" :label="assigneeLabel" @remove="patch({ assignee: undefined })" />
        <SharedFilterChip v-if="source !== 'all'" :label="t(`vendor.leads.filter.source.${source}`)" @remove="patch({ source: undefined })" />
        <SharedFilterChip v-if="customer" :label="customerLabel" @remove="patch({ customer_id: undefined })" />
      </template>
    </SharedFilterBar></template>
<p v-if="data" class="text-sm text-muted" data-testid="leads-result-count">{{ t('vendor.pagination.total', { count: data.total }, data.total) }}</p>
<SharedDataTable :rows="items" :columns="columns" row-key="id" :row-to="to" :loading="pending" :error="error" :empty-text="t(filtered ? 'vendor.leads.noResults' : 'vendor.leads.empty')" :caption="t('vendor.leads.title')" :page="page" :pages="pages" @retry="refresh" @update:page="value => patch({ page: value })">
  <template #name-cell="{ row: { original: l } }"><NuxtLink :to="to(l)" dir="auto" data-testid="lead-row" class="block min-w-0 truncate font-medium hover:underline">{{ l.name }}</NuxtLink></template>
  <template #source-cell="{ row: { original: l } }"><SharedStatusBadge :tone="sourceBadge(l).tone" :label="t(sourceBadge(l).labelKey)" /></template>
  <template #company-cell="{ row: { original: l } }"><span dir="auto" class="block min-w-0 truncate">{{ l.company ?? t('app.notAvailable') }}</span></template>
  <template #users-cell="{ row: { original: l } }"><span class="tabular-nums">{{ l.users ?? t('app.notAvailable') }}</span></template>
  <template #status-cell="{ row: { original: l } }"><SharedStatusBadge :tone="badge(l).tone" :label="t(badge(l).labelKey)" /></template>
  <template #assignee-cell="{ row: { original: l } }">{{ l.assignee?.display_name ?? t('vendor.leads.unassigned') }}</template>
  <template #received-cell="{ row: { original: l } }">{{ date(l.created_at) }}</template>
  <template #mobile-row="{ row: l }"><div class="flex flex-wrap items-start justify-between gap-4">
            <h2 dir="auto" class="min-w-0 text-lg font-semibold [overflow-wrap:anywhere]"><NuxtLink data-testid="lead-row" :to="to(l)">{{ l.name }}</NuxtLink></h2>
            <div class="flex flex-wrap items-center gap-2"><SharedStatusBadge :tone="sourceBadge(l).tone" :label="t(sourceBadge(l).labelKey)" /><SharedStatusBadge :tone="badge(l).tone" :label="t(badge(l).labelKey)" /></div>
          </div>
          <dl class="mt-3 grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
            <div><dt class="text-muted">{{ t('vendor.leads.columns.company') }}</dt><dd dir="auto" class="[overflow-wrap:anywhere]">{{ l.company ?? t('app.notAvailable') }}</dd></div>
            <div><dt class="text-muted">{{ t('vendor.leads.columns.users') }}</dt><dd class="tabular-nums">{{ l.users ?? t('app.notAvailable') }}</dd></div>
            <div><dt class="text-muted">{{ t('vendor.leads.columns.assignee') }}</dt><dd>{{ l.assignee?.display_name ?? t('vendor.leads.unassigned') }}</dd></div>
            <div><dt class="text-muted">{{ t('vendor.leads.columns.received') }}</dt><dd>{{ date(l.created_at) }}</dd></div>
          </dl></template>
</SharedDataTable>
</SharedListPage>
</template>
