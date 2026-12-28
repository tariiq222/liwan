<script setup lang="ts">
import { PurchaseBillingStatusSchema, PurchaseOrderStateSchema, PurchaseReceiptStatusSchema, type PurchaseOrderListItem } from '@liwan/contracts'
import { PURCHASE_LIST_KEYS, PURCHASE_LIST_PATH, PURCHASE_PAGE_SIZE, parsePurchaseListQuery } from '@/composables/purchase/purchaseListParams'
import { usePurchaseOrders } from '@/composables/purchase/usePurchaseOrders'
import { listLocation, safeListReturnTo, useLastPageClamp, useRouteListFilters } from '@/composables/useRouteListFilters'
import PurchaseOrderTable from './PurchaseOrderTable.vue'

// The body of the purchase page: the filter bar (search by number, vendor or the vendor's reference, the state and the
// receipt and billing status), then the table in one card with its pager. The filters live in the URL query, so a record
// and the browser's Back return to the same list. `background` is the list behind the create panel: it reads its filters
// from the panel's returnTo. The page owns the SharedListPage shell.
const props = defineProps<{ background?: boolean }>()
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const { hydrated, filterQuery, search, update } = useRouteListFilters({ background: () => props.background, fallbackPath: () => PURCHASE_LIST_PATH, safeReturnTo: value => safeListReturnTo(PURCHASE_LIST_PATH, value) })

const state = computed(() => parsePurchaseListQuery(filterQuery.value))
const query = usePurchaseOrders(state, () => can('purchase.orders.read'))
const items = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / PURCHASE_PAGE_SIZE)))
useLastPageClamp({ page: () => state.value.page, total: () => query.data.value?.total, pageSize: PURCHASE_PAGE_SIZE })
const activeCount = computed(() => Number(Boolean(state.value.q)) + Number(state.value.state !== null) + Number(state.value.receipt !== null) + Number(state.value.billing !== null))
const backTo = computed(() => listLocation(PURCHASE_LIST_PATH, PURCHASE_LIST_KEYS, filterQuery.value, route.hash))
const recordTo = (order: PurchaseOrderListItem) => ({ path: `${PURCHASE_LIST_PATH}/${order.id}`, query: { returnTo: backTo.value } })

const ANY = 'any'
const choices = (values: readonly string[], prefix: string, anyLabel: string) => [{ value: ANY, label: anyLabel }, ...values.map(value => ({ value, label: t(`${prefix}.${value}`) }))]
const stateItems = computed(() => choices(PurchaseOrderStateSchema.options, 'purchase.state', t('purchase.filters.anyState')))
const receiptItems = computed(() => choices(PurchaseReceiptStatusSchema.options, 'purchase.receiptStatus', t('purchase.filters.anyReceipt')))
const billingItems = computed(() => choices(PurchaseBillingStatusSchema.options, 'purchase.billingStatus', t('purchase.filters.anyBilling')))
function setFilter(key: 'state' | 'receipt' | 'billing', value: unknown) { void update({ [key]: value === ANY ? undefined : String(value), page: undefined }) }
function clearFilters() { search.value = ''; void update({ q: undefined, state: undefined, receipt: undefined, billing: undefined, page: undefined }) }
const emptyText = computed(() => t(activeCount.value ? 'app.noResults' : 'purchase.empty'))
</script>

<template>
  <SharedForbiddenState v-if="!can('purchase.orders.read')" />
  <div v-else class="flex min-w-0 flex-col gap-4">
    <SharedListCard>
      <template #filters>
        <SharedFilterBar embedded class="w-full" :active-count="activeCount" :disabled="!hydrated" @clear="clearFilters">
          <template #search>
            <form @submit.prevent="update({ q: search.trim() || undefined, page: undefined })">
              <UInput v-model="search" class="w-full" icon="i-lucide-search" :placeholder="t('purchase.search')" :aria-label="t('purchase.search')" :disabled="!hydrated" data-testid="purchase-search" />
            </form>
          </template>
          <USelect :model-value="state.state ?? ANY" :items="stateItems" :aria-label="t('purchase.columns.state')" :disabled="!hydrated" data-testid="purchase-state" @update:model-value="setFilter('state', $event)" />
          <USelect :model-value="state.receipt ?? ANY" :items="receiptItems" :aria-label="t('purchase.columns.receipt')" :disabled="!hydrated" data-testid="purchase-receipt" @update:model-value="setFilter('receipt', $event)" />
          <USelect :model-value="state.billing ?? ANY" :items="billingItems" :aria-label="t('purchase.columns.billing')" :disabled="!hydrated" data-testid="purchase-billing" @update:model-value="setFilter('billing', $event)" />
        </SharedFilterBar>
      </template>
      <SharedPageState v-if="query.error.value && !query.data.value" :error="query.error.value" @retry="query.refetch()" />
      <SharedEmptyState v-else-if="!query.isPending.value && !items.length" class="m-(--liwan-card-pad-dense)" :title="emptyText">
        <template v-if="activeCount" #action><UButton color="neutral" variant="outline" size="sm" :disabled="!hydrated" :label="t('purchase.clear')" @click="clearFilters" /></template>
        <template v-else-if="can('purchase.orders.manage')" #action>
          <UButton :to="{ path: '/purchase/new', query: { returnTo: backTo } }" icon="i-lucide-plus" :disabled="!hydrated" :label="t('purchase.new')" data-testid="purchase-empty-new" />
        </template>
      </SharedEmptyState>
      <PurchaseOrderTable v-else :rows="items" :loading="query.isPending.value" :error="null" :record-to="recordTo" @retry="query.refetch()" />
      <template v-if="query.data.value && items.length" #footer>
        <SharedListFooter :count-label="t('purchase.footer', { shown: items.length, total }, total)" :page="state.page" :pages="pages" :disabled="!hydrated || query.isFetching.value" @update:page="value => update({ page: value > 1 ? String(value) : undefined })" />
      </template>
    </SharedListCard>
  </div>
</template>
