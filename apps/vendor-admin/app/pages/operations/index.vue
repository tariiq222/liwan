<script setup lang="ts">
import { formatBusinessDateTime } from '@/utils/vendorTime'
import type { TableColumn } from '@nuxt/ui'
import { operationStatusBadge } from '@/utils/vendorBadges'
import type { OperationFeed } from '@liwan/commercial-contracts'
import { OPERATION_STATUS_FILTERS, operationFilterLabelKey, operationStatusFilter, operationTargetTo } from '@/utils/vendorOperations'
import { isNotAvailable } from '@/utils/vendorSubscriptions'
definePageMeta({ capability: 'vendor.read' })
const { t } = useI18n(); const route = useRoute(); const router = useRouter(); const hydrated = useHydrated(); const { request } = useVendorApi()
const tenantId = computed(() => (typeof route.query.tenant_id === 'string' ? route.query.tenant_id : ''))
const status = computed(() => operationStatusFilter(route.query.status))
const page = computed(() => Math.max(1, Number(route.query.page ?? 1) || 1))
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total ?? 0) / 25)))
function patch(change: Record<string, unknown>) { void router.replace({ path: '/operations', query: { ...route.query, page: undefined, ...change } }) }
const { data, error, pending, refresh } = await useAsyncData(() => `vendor:operations:all:${tenantId.value}:${status.value}:${page.value}`, () => request<{ items: OperationFeed[]; total: number }>('operations', { query: { source: 'all', tenant_id: tenantId.value || undefined, status: status.value === 'all' ? undefined : status.value, page: page.value > 1 ? page.value : undefined } }), { watch: [tenantId, status, page] })
// The workspace filter asks the server: the chosen workspace is read by its id (so a direct link shows its name), and the picker searches
// by the typed text once it is opened or typed into. Rows carry their own workspace name.
const { data: chosenTenant } = await useVendorTenant(tenantId)
const tenantSearch = ref('')
const tenantQuery = refDebounced(tenantSearch, 250)
const tenantResults = ref<{ id: string; name: string }[]>([])
const tenantsFailed = ref(false)
let tenantSearchRound = 0
async function searchTenants() {
  const round = ++tenantSearchRound
  try {
    const result = await request<{ items: { id: string; name: string }[]; total: number }>('tenants', { query: { q: tenantQuery.value.trim() || undefined } })
    if (round === tenantSearchRound) { tenantResults.value = result.items; tenantsFailed.value = false }
  } catch {
    if (round === tenantSearchRound) tenantsFailed.value = true
  }
}
watch(tenantQuery, () => { void searchTenants() })
const tenantName = (id: string) => [chosenTenant.value, ...tenantResults.value].find(tenant => tenant?.id === id)?.name ?? id
const targetName = (op: OperationFeed) => op.tenant_name ?? tenantName(op.tenant_id)
const tenantItems = computed(() => [
  { value: 'all', label: t('vendor.operations.allTenants') },
  ...(tenantId.value ? [{ value: tenantId.value, label: tenantName(tenantId.value) }] : []),
  ...tenantResults.value.filter(tenant => tenant.id !== tenantId.value).map(tenant => ({ value: tenant.id, label: tenant.name })),
])
const statusItems = computed(() => OPERATION_STATUS_FILTERS.map(value => ({ value, label: t(operationFilterLabelKey(value)) })))
const filtered = computed(() => Boolean(tenantId.value) || status.value !== 'all')
// The chosen workspace's id when no commercial customer owns it (else empty): this page then carries its panels.
const { data: unownedId, error: ownerError, refresh: refreshOwner } = await useAsyncData(() => `vendor:tenant-unowned:${tenantId.value}`, async () => {
  const id = tenantId.value
  if (!id) return ''
  try {
    const { items } = await request<{ items: { tenant_id: string | null }[] }>('commercial/customers', { query: { tenant_id: id, limit: 1 } })
    return items.some(customer => customer.tenant_id === id) ? '' : id
  } catch (cause) {
    // 404/501: the customers service has no such route, so there is no customer page to go to.
    if (isNotAvailable(cause)) return id
    throw cause
  }
})

const items = computed(() => data.value?.items ?? [])
const operationTo = (op: OperationFeed) => ({ path: `/operations/${op.id}`, query: { source: op.source, returnTo: route.fullPath } })
function operationTime(op: OperationFeed) {
 const value = op.source === 'shared' ? (op.last_event_at ?? op.created_at) : op.updated_at
 const time = new Date(value ?? '')
 return `${t(op.source === 'shared' ? (op.last_event_at ? 'vendor.operations.lastEvent' : 'vendor.operations.created') : 'vendor.operations.updated')}: ${Number.isNaN(time.getTime()) ? t('app.notAvailable') : formatBusinessDateTime(time)}`
}

const columns = computed<TableColumn<(typeof items.value)[number]>[]>(() => [
  { id: 'type', header: t('vendor.operations.type'), meta: { class: { th: 'min-w-44', td: 'max-w-0' } } },
  { id: 'status', header: t('vendor.common.status'), meta: { class: { th: 'w-36', td: 'w-36 whitespace-nowrap' } } },
  { id: 'stage', header: t('vendor.operations.stage'), meta: { class: { th: 'w-36', td: 'w-36 whitespace-nowrap' } } },
  { id: 'target', header: t('vendor.operations.target'), meta: { class: { th: 'w-44', td: 'w-44 max-w-0' } } },
  { id: 'time', header: t('vendor.operations.updated'), meta: { class: { th: 'w-52', td: 'w-52 whitespace-nowrap' } } },
])
</script>
<template>
<SharedListPage :title="t('vendor.operations.title')">

<template #filters><SharedFilterBar :active-count="Number(Boolean(tenantId)) + Number(status !== 'all')" @clear="router.replace('/operations')">
      <SharedFilterField :label="t('vendor.operations.tenantFilter')" for="operations-tenant"><USelectMenu id="operations-tenant" v-model:search-term="tenantSearch" :model-value="tenantId || 'all'" :items="tenantItems" value-key="value" :ignore-filter="true" :search-input="{ placeholder: t('vendor.operations.tenantSearch') }" class="w-full" :disabled="!hydrated" @update:open="open => { if (open) void searchTenants() }" @update:model-value="patch({ tenant_id: $event && $event !== 'all' ? $event : undefined })" />
        <UAlert v-if="tenantsFailed" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="t('vendor.operations.tenantsLoadFailed')" :actions="[{ label: t('app.retry'), onClick: () => searchTenants() }]" data-testid="operations-tenants-error" />
      </SharedFilterField>
      <SharedFilterChoice :label="t('vendor.common.status')" :model-value="status" :items="statusItems" :disabled="!hydrated" @update:model-value="patch({ status: $event && $event !== 'all' ? $event : undefined })" />
      <template #active><SharedFilterChip v-if="tenantId" :label="tenantName(tenantId)" @remove="patch({ tenant_id: undefined })" /><SharedFilterChip v-if="status !== 'all'" :label="t(operationFilterLabelKey(status))" @remove="patch({ status: undefined })" /></template>
    </SharedFilterBar></template>
<SharedPageState v-if="ownerError" :error="ownerError" @retry="refreshOwner" />
<!-- While the next workspace is looked up the answer is still the previous one's: show only the panels of the workspace the filter names. -->
<VendorUnownedWorkspace v-else-if="unownedId && unownedId === tenantId" :key="unownedId" :tenant-id="unownedId" />
<p v-if="data" class="text-sm text-muted" data-testid="operations-result-count">{{ t('vendor.pagination.total', { count: data.total }, data.total) }}</p>

<SharedDataTable  :rows="items" :columns="columns" row-key="id" :row-to="operationTo" :loading="pending" :error="error" :empty-text="t(filtered ? 'vendor.operations.noResults' : 'vendor.operations.empty')" :caption="t('vendor.operations.title')" @retry="refresh" :page="page" :pages="pages" @update:page="value => patch({ page: value })">
  <template #type-cell="{ row: { original: op } }"><NuxtLink :to="operationTo(op)" data-testid="operation-row" class="block min-w-0 truncate font-medium hover:underline">{{ t(`vendor.operations.types.${op.type}`,op.type) }}</NuxtLink></template>
  <template #status-cell="{ row: { original: op } }"><SharedStatusBadge  :tone="operationStatusBadge(op.status).tone" :label="operationStatusBadge(op.status).labelKey ? t(operationStatusBadge(op.status).labelKey) : op.status" /></template>
  <template #stage-cell="{ row: { original: op } }">{{ t(`vendor.operations.stages.${op.stage}`,op.stage) }}</template>
  <template #target-cell="{ row: { original: op } }"><NuxtLink :to="operationTargetTo(op)" class="block min-w-0 truncate text-primary hover:underline" data-testid="operation-target"><bdi>{{ targetName(op) }}</bdi></NuxtLink></template>
  <template #time-cell="{ row: { original: op } }">{{ operationTime(op) }}</template>
  <template #mobile-row="{ row: op }"><div class="flex flex-wrap justify-between gap-2"><NuxtLink :to="operationTo(op)" data-testid="operation-row" class="font-medium">{{ t(`vendor.operations.types.${op.type}`, op.type) }}</NuxtLink><SharedStatusBadge  :tone="operationStatusBadge(op.status).tone" :label="operationStatusBadge(op.status).labelKey ? t(operationStatusBadge(op.status).labelKey) : op.status" /></div>
          <p class="mt-1 text-sm text-muted">{{ t('vendor.operations.stage') }}: {{ t(`vendor.operations.stages.${op.stage}`, op.stage) }} · {{ t('vendor.operations.target') }}: <NuxtLink :to="operationTargetTo(op)" class="text-primary hover:underline" data-testid="operation-target"><bdi>{{ targetName(op) }}</bdi></NuxtLink></p>
          <p class="mt-1 text-xs text-muted">{{ operationTime(op) }}</p></template>
</SharedDataTable>
</SharedListPage>
</template>
