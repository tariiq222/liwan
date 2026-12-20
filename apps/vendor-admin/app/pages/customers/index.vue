<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { ClientRow } from '@liwan/commercial-contracts'
import { cadenceLabel, formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { customerDisplayBadge, operationStatusBadge } from '@/utils/vendorBadges'
import { CLIENT_ENDS_FILTERS, CLIENT_PAGE_SIZE, CLIENT_STATE_FILTERS, CLIENT_TURN_FILTERS, clientFigureTiles, clientFilterCount, clientFilters, clientListQuery, clientTo, sortOfTable, tableSortOf } from '@/utils/vendorClients'
import { formatAgreedStorage } from '@/utils/storage'
import { appName } from '@/utils/vendorCommercial'
import { isNotAvailable } from '@/utils/vendorSubscriptions'
import { formatBusinessDate } from '@/utils/vendorTime'
import { useVendorCommercial } from '@/composables/useVendorCommercial'
import { useVendorSubscriptions } from '@/composables/useVendorSubscriptions'
definePageMeta({ capability: 'vendor.read' })
const { t, locale } = useI18n(); const route = useRoute(); const router = useRouter(); const hydrated = useHydrated(); const api = useVendorSubscriptions(); const { can } = useVendorContext()
const { shown: kpisShown } = useKpiVisibility()
// What this reader may use: a link that asks for more is read as if it did not.
const readsMoney = computed(() => can('vendor.invoices.read') || can('vendor.subscriptions.manage'))
const readsSellers = computed(() => can('vendor.subscriptions.manage'))
const readsDeals = computed(() => can('vendor.billing.manage') || can('vendor.deals.approve') || can('vendor.subscriptions.manage'))
const filters = computed(() => clientFilters(route.query, { seller: readsSellers.value, amount: readsMoney.value, turn: readsDeals.value }))
function patch(change: Record<string, unknown>) { void router.replace({ path: '/customers', query: { ...route.query, page: undefined, ...change } }) }
// A select reports its value; "all" is no filter.
const choose = (key: string, value: unknown) => patch({ [key]: value && value !== 'all' ? value : undefined })
const { data, error, pending, refresh } = await useAsyncData(() => `vendor:clients:${JSON.stringify(filters.value)}`, () => api.listClients(clientListQuery(filters.value)), { watch: [filters] })
// The figures count all customers whatever the list shows, so they are asked for once a visit, apart from the list, and not again for a filter or a page. A hidden strip asks for nothing.
const { data: figures, refresh: refreshFigures } = await useAsyncData('vendor:clients:figures', async () => (kpisShown.value ? (await api.listClients({ figures: 1 })).figures ?? null : null), { watch: [kpisShown] })
// Application names come from the release catalog, in the language of the page, newest release first; an application no release lists shows by its id.
const { data: releases } = await useAsyncData('vendor:clients:releases', () => useVendorCommercial().releases().catch(() => []))
// The field keeps what is typed; the URL (the source of the filter) follows after a pause so each keystroke does not refetch.
const search = ref(filters.value.q)
watch(() => filters.value.q, value => { search.value = value })
const patchSearch = useDebounceFn(() => patch({ q: search.value || undefined }), 300)
const unavailable = computed(() => isNotAvailable(error.value))
const items = computed<ClientRow[]>(() => data.value?.items ?? [])
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total ?? 0) / CLIENT_PAGE_SIZE)))
const now = new Date()

const days = (count: number) => t('vendor.today.duration', { count }, count)
const choice = (keys: readonly string[], label: (key: string) => string) => keys.map(value => ({ value, label: label(value) }))
const stateItems = computed(() => choice(CLIENT_STATE_FILTERS, value => t(`vendor.customers.filter.${value}`)))
const turnItems = computed(() => choice(CLIENT_TURN_FILTERS, value => t(`vendor.customers.turnFilters.${value}`)))
const endsItems = computed(() => choice(CLIENT_ENDS_FILTERS, value => (value === 'all' ? t('vendor.customers.endsFilters.all') : t('vendor.customers.endsFilters.within', { duration: days(Number(value)) }))))
const appNames = computed(() => new Map((releases.value ?? []).flatMap(release => release.applications).reverse().map(app => [app.id, appName(app, locale.value)])))
const appLabel = (id: string) => appNames.value.get(id) ?? id
const appItems = computed(() => [{ value: 'all', label: t('vendor.customers.allApps') }, ...(data.value?.facets.apps ?? []).map(id => ({ value: id, label: appLabel(id) }))])
const sellerItems = computed(() => [{ value: 'all', label: t('vendor.customers.allSellers') }, ...(data.value?.facets.sellers ?? []).map(seller => ({ value: String(seller.id), label: seller.display_name }))])
const sellerLabel = computed(() => sellerItems.value.find(item => item.value === filters.value.seller)?.label ?? filters.value.seller)
// What sits behind the filters button: everything but the search and whose turn it is.
const moreCount = computed(() => clientFilterCount({ ...filters.value, q: '', turn: 'all' }))
const figureTiles = computed(() => (figures.value ? clientFigureTiles(figures.value, {
  label: key => t(`vendor.customers.figures.${key}`), hint: (_key, count) => t('vendor.customers.figures.within', { duration: days(count) }), money: amount => formatCommercialMoney(amount, locale.value),
}) : []))
const activeTo = computed(() => ({ path: '/customers', query: { ...route.query, page: undefined, state: 'active' } }))

const to = (row: ClientRow) => clientTo(row, route.fullPath)
const rowKey = (row: ClientRow) => row.customer_id ?? row.tenant_id!
const money = (amount: NonNullable<ClientRow['due']>) => formatCommercialMoney(amount, locale.value)
const appsText = (row: ClientRow) => row.apps.map(appLabel).join(t('vendor.agreements.separator'))
const usersText = (row: ClientRow) => (row.users === null ? null : t('vendor.customers.usersCount', { count: row.users }, row.users))
const storageText = (row: ClientRow) => (row.storage_mb === null ? null : formatAgreedStorage(row.storage_mb))
const capacityText = (row: ClientRow) => [usersText(row), storageText(row)].filter(Boolean).join(' · ')
const agreedText = (row: ClientRow) => (row.agreed ? `${money(row.agreed.amount)} · ${cadenceLabel(row.agreed.cadence, t)}` : null)
const dateText = (row: ClientRow) => (row.renewal_at ? formatBusinessDate(row.renewal_at) : null)
const dateLabel = (row: ClientRow) => t(row.subscription_state === 'trial' ? 'vendor.customers.trialEnds' : 'vendor.customers.renews')
const sellerText = (row: ClientRow) => row.seller?.display_name ?? null
// The workspace is mentioned only when it needs a look: a normal one says nothing, and a customer that has not started has none to speak of.
const NORMAL_WORKSPACE = ['registered', 'active']
const RUNNING = ['active', 'trial', 'past_due']
const workspaceNote = (row: ClientRow) => (row.tenant_status
  ? (NORMAL_WORKSPACE.includes(row.tenant_status) ? null : t(operationStatusBadge(row.tenant_status).labelKey))
  : (row.subscription_state && RUNNING.includes(row.subscription_state) ? t('vendor.customers.noWorkspace') : null))

// Cells breathe: two-line cells get the same vertical padding as one-line ones.
const cell = (width: string, extra = '') => ({ th: `${width} whitespace-normal`, td: `${width} py-2.5 ${extra}`.trim() })
const columns = computed<TableColumn<ClientRow>[]>(() => [
  { id: 'name', header: t('vendor.customers.title'), meta: { class: { th: 'min-w-44 w-[12%]', td: 'max-w-0 py-2.5' } } },
  { id: 'status', header: t('vendor.common.status'), meta: { class: cell('w-28') } },
  ...(readsDeals.value ? [{ id: 'turn', header: t('vendor.customers.col.turn'), meta: { class: { th: 'min-w-36 w-[16%]', td: 'min-w-36 py-2.5' } } }] : []),
  ...(readsMoney.value ? [{ id: 'due', header: t('vendor.customers.col.due'), meta: { numeric: true, class: cell('w-20', 'whitespace-nowrap') } }] : []),
  { id: 'apps', header: t('vendor.customers.col.apps'), meta: { class: cell('w-20', 'whitespace-nowrap') } },
  { id: 'capacity', header: t('vendor.customers.col.capacity'), meta: { class: cell('w-24') } },
  ...(readsMoney.value ? [{ id: 'agreed', header: t('vendor.customers.col.agreed'), meta: { sortable: true, class: cell('w-32') } }] : []),
  { id: 'renewal', header: t('vendor.customers.col.next'), meta: { sortable: true, class: cell('w-28', 'whitespace-nowrap') } },
])
// A sortable column asks for the server's sort of that name.
const sortKeys = { agreed: 'amount', renewal: 'next' }
</script>
<template>
<SharedListPage :title="t('vendor.customers.title')" :create-to="can('vendor.tenants.manage') ? { path: '/customers/new', query: { returnTo: route.fullPath } } : undefined" :create-label="t('vendor.customers.new')" create-test-id="vendor-customer-new">
<template #kpis><SharedKpiStrip v-if="hydrated && figureTiles.length" :tiles="figureTiles" :label="t('vendor.customers.figures.label')" data-testid="customers-figures" /></template>
<template #filters><SharedFilterBar inline :active-count="clientFilterCount(filters)" @clear="router.replace('/customers')">
      <template #search><UInput v-model="search" :aria-label="t('vendor.customers.search')" :placeholder="t('vendor.customers.search')" icon="i-lucide-search" :disabled="!hydrated" @update:model-value="patchSearch()" /></template>
      <SharedFilterField v-if="readsDeals" class="w-full md:w-auto" :label="t('vendor.customers.turnFilter')" for="customer-turn-filter"><USelect id="customer-turn-filter" class="w-full md:w-40" :model-value="filters.turn" :items="turnItems" :disabled="!hydrated" @update:model-value="choose('turn', $event)" /></SharedFilterField>
      <SharedFilterPopover :count="moreCount" :disabled="!hydrated">
        <SharedFilterField :label="t('vendor.common.status')" for="customer-state-filter"><USelect id="customer-state-filter" class="w-full" :model-value="filters.state" :items="stateItems" @update:model-value="choose('state', $event)" /></SharedFilterField>
        <SharedFilterField v-if="readsSellers" :label="t('vendor.customers.sellerFilter')" for="customer-seller-filter"><USelect id="customer-seller-filter" class="w-full" :model-value="filters.seller || 'all'" :items="sellerItems" @update:model-value="choose('seller', $event)" /></SharedFilterField>
        <SharedFilterField :label="t('vendor.customers.appFilter')" for="customer-app-filter"><USelect id="customer-app-filter" class="w-full" :model-value="filters.app || 'all'" :items="appItems" @update:model-value="choose('app', $event)" /></SharedFilterField>
        <SharedFilterField :label="t('vendor.customers.endsFilter')" for="customer-ends-filter"><USelect id="customer-ends-filter" class="w-full" :model-value="filters.ends" :items="endsItems" @update:model-value="choose('ends', $event)" /></SharedFilterField>
      </SharedFilterPopover>
      <template #active>
        <SharedFilterChip v-if="filters.q" :label="filters.q" @remove="patch({ q: undefined })" />
        <SharedFilterChip v-if="filters.turn !== 'all'" :label="t(`vendor.customers.turnFilters.${filters.turn}`)" @remove="patch({ turn: undefined })" />
        <SharedFilterChip v-if="filters.state !== 'all'" :label="t(`vendor.customers.filter.${filters.state}`)" @remove="patch({ state: undefined })" />
        <SharedFilterChip v-if="filters.seller" :label="sellerLabel" @remove="patch({ seller: undefined })" />
        <SharedFilterChip v-if="filters.app" :label="appLabel(filters.app)" @remove="patch({ app: undefined })" />
        <SharedFilterChip v-if="filters.ends !== 'all'" :label="t('vendor.customers.endsFilters.within', { duration: days(Number(filters.ends)) })" @remove="patch({ ends: undefined })" />
      </template>
    </SharedFilterBar></template>
<p v-if="data" class="text-sm text-muted" data-testid="customers-result-count">{{ t('vendor.customers.count', { count: data.total }, data.total) }}<template v-if="data.active">{{ t('vendor.agreements.separator') }}<NuxtLink :to="activeTo" class="text-default underline-offset-2 hover:underline" data-testid="customers-active-link">{{ t('vendor.customers.activeCount', { count: data.active }, data.active) }}</NuxtLink></template></p>
<UAlert v-if="unavailable" color="neutral" variant="subtle" icon="i-lucide-clock" :title="t('vendor.customers.notAvailable')" :description="t('vendor.customers.notAvailableHint')" />
<SharedDataTable v-else :rows="items" :columns="columns" :row-key="rowKey" :row-to="to" :loading="pending" :error="error" :empty-text="t(clientFilterCount(filters) ? 'vendor.customers.noResults' : 'vendor.customers.empty')" :caption="t('vendor.customers.title')" :sort="tableSortOf(filters.sort)" :sort-keys="sortKeys" @update:sort="value => patch({ sort: sortOfTable(value) })" @retry="() => { void refresh(); void refreshFigures() }" :page="filters.page" :pages="pages" @update:page="value => patch({ page: value })">
  <template #name-cell="{ row: { original: c } }"><NuxtLink :to="to(c)" data-testid="customer-row" class="block min-w-0 truncate font-medium hover:underline">{{ c.name }}</NuxtLink><span v-if="sellerText(c)" class="mt-0.5 block truncate text-xs text-muted" data-testid="customer-seller">{{ sellerText(c) }}</span></template>
  <template #status-cell="{ row: { original: c } }"><div class="flex flex-col items-start gap-1"><SharedStatusBadge v-if="c.setup_required" tone="warning" :label="t('vendor.customers.setupRequired')" data-testid="setup-required" /><SharedStatusBadge v-if="c.subscription_state" :tone="customerDisplayBadge(c.subscription_state).tone" :label="t(customerDisplayBadge(c.subscription_state).labelKey)" /><SharedStatusBadge v-else-if="c.customer_id" tone="neutral" variant="outline" :label="t('vendor.customers.noSubscription')" /><SharedStatusBadge v-else tone="neutral" variant="outline" :label="t('vendor.customers.noCommercial')" data-testid="no-commercial" /></div><span v-if="workspaceNote(c)" class="mt-1 block text-xs text-status-warning-foreground" data-testid="workspace-note">{{ workspaceNote(c) }}</span></template>
  <template #turn-cell="{ row: { original: c } }"><VendorClientTurn v-if="c.turn" :turn="c.turn" :seller="sellerText(c)" :now="now" /><span v-else class="text-muted">{{ t('app.notAvailable') }}</span></template>
  <template #due-cell="{ row: { original: c } }"><bdi v-if="c.due" dir="ltr" class="font-semibold tabular-nums text-status-danger-foreground" data-testid="customer-due">{{ money(c.due) }}</bdi><template v-else>{{ t('app.notAvailable') }}</template></template>
  <template #apps-cell="{ row: { original: c } }"><span :title="appsText(c)">{{ c.apps.length ? t('vendor.customers.appsCount', { count: c.apps.length }, c.apps.length) : t('app.notAvailable') }}</span></template>
  <template #capacity-cell="{ row: { original: c } }"><template v-if="capacityText(c)"><span class="tabular-nums">{{ usersText(c) }}</span><bdi v-if="storageText(c)" dir="ltr" class="block text-xs text-muted tabular-nums">{{ storageText(c) }}</bdi></template><template v-else>{{ t('app.notAvailable') }}</template></template>
  <template #agreed-cell="{ row: { original: c } }"><template v-if="c.agreed"><bdi dir="ltr" class="font-semibold tabular-nums">{{ money(c.agreed.amount) }}</bdi><span class="block text-xs text-muted">{{ cadenceLabel(c.agreed.cadence, t) }}</span></template><template v-else>{{ t('app.notAvailable') }}</template></template>
  <template #renewal-cell="{ row: { original: c } }"><template v-if="dateText(c)"><bdi dir="ltr" class="tabular-nums">{{ dateText(c) }}</bdi><span class="block text-xs text-muted">{{ dateLabel(c) }}</span></template><template v-else>{{ t('app.notAvailable') }}</template></template>
  <template #mobile-row="{ row: c }"><div class="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
            <h2 class="min-w-0 text-lg font-semibold"><NuxtLink data-testid="customer-row" :to="to(c)">{{ c.name }}</NuxtLink></h2>
            <div class="flex flex-wrap items-center gap-2">
              <SharedStatusBadge v-if="c.setup_required" tone="warning" :label="t('vendor.customers.setupRequired')" data-testid="setup-required" />
              <SharedStatusBadge v-if="c.subscription_state" :tone="customerDisplayBadge(c.subscription_state).tone" :label="t(customerDisplayBadge(c.subscription_state).labelKey)" />
              <SharedStatusBadge v-else-if="c.customer_id" tone="neutral" variant="outline" :label="t('vendor.customers.noSubscription')" />
              <SharedStatusBadge v-else tone="neutral" variant="outline" :label="t('vendor.customers.noCommercial')" data-testid="no-commercial" />
              <SharedStatusBadge v-if="workspaceNote(c)" tone="warning" variant="outline" :label="workspaceNote(c) ?? ''" data-testid="workspace-note" />
            </div>
          </div>
          <VendorClientTurn v-if="c.turn" class="mt-2" :turn="c.turn" :seller="sellerText(c)" :now="now" />
          <p v-if="c.due" class="mt-1 text-sm"><span class="text-muted">{{ t('vendor.customers.col.due') }}</span> <bdi dir="ltr" class="font-semibold tabular-nums text-status-danger-foreground">{{ money(c.due) }}</bdi></p>
          <p v-if="c.apps.length || capacityText(c)" class="mt-2 line-clamp-2 text-xs text-muted">{{ [appsText(c), capacityText(c)].filter(Boolean).join(' · ') }}</p>
          <p v-if="agreedText(c) || dateText(c)" class="mt-0.5 text-xs text-muted"><bdi v-if="agreedText(c)" dir="ltr" class="tabular-nums">{{ agreedText(c) }}</bdi><template v-if="agreedText(c) && dateText(c)"> · </template><template v-if="dateText(c)">{{ dateLabel(c) }} <bdi dir="ltr" class="tabular-nums">{{ dateText(c) }}</bdi></template></p>
          <p v-if="sellerText(c)" class="mt-0.5 text-xs text-muted">{{ sellerText(c) }}</p></template>
</SharedDataTable>
</SharedListPage>
</template>
