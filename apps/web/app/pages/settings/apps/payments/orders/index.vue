<script setup lang="ts">
import PaymentOrderTable from '@/components/payments/PaymentOrderTable.vue'
import { PAYMENT_ORDER_PAGE_SIZE, paymentOrderFiltersFromQuery, paymentOrderListParams } from '@/composables/paymentOrders'
import { useLastPageClamp } from '@/composables/useRouteListFilters'
import { usePaymentOrders } from '@/composables/usePaymentOrders'

// The online orders of the company: filtered by refund due, review and confirmation. The filters and the page live in
// the address (`?refund_due=&needs_attention=&state=&page=`), so they survive refresh and back, and a record keeps them.
const ALL = 'all'
const FLAGS = ['true', 'false'] as const
const STATES = ['open', 'confirmed', 'cancelled'] as const
const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const forbidden = computed(() => !can('payments.orders.read'))

const filters = computed(() => paymentOrderFiltersFromQuery(route.query))
const query = usePaymentOrders(() => paymentOrderListParams(filters.value))
const items = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / PAYMENT_ORDER_PAGE_SIZE)))
useLastPageClamp({ page: () => filters.value.page, total: () => query.data.value?.total, pageSize: PAYMENT_ORDER_PAGE_SIZE })
const activeFilterCount = computed(() => [filters.value.refundDue, filters.value.needsAttention, filters.value.state].filter(Boolean).length)

const withAll = (options: { value: string; label: string }[]) => [{ value: ALL, label: t('payments.onlineOrders.filters.all') }, ...options]
const flagItems = (key: 'refundDue' | 'attention') => withAll(FLAGS.map(value => ({ value, label: t(`payments.onlineOrders.filters.${key}.${value === 'true' ? 'yes' : 'no'}`) })))
const selects = computed(() => [
  { key: 'refund_due', label: t('payments.onlineOrders.filters.refundDue.label'), value: filters.value.refundDue, items: flagItems('refundDue') },
  { key: 'needs_attention', label: t('payments.onlineOrders.filters.attention.label'), value: filters.value.needsAttention, items: flagItems('attention') },
  { key: 'state', label: t('payments.onlineOrders.filters.state.label'), value: filters.value.state, items: withAll(STATES.map(value => ({ value, label: t(`payments.onlineOrders.filters.state.${value}`) }))) },
])

function update(values: Record<string, string | undefined>) {
  if (!hydrated.value) return
  void router.replace({ query: { ...route.query, page: undefined, ...values } })
}
const clear = () => update({ refund_due: undefined, needs_attention: undefined, state: undefined })
const setPage = (page: number) => update({ page: page > 1 ? String(page) : undefined })
const orderTo = (id: number) => ({ path: `/settings/apps/payments/orders/${id}`, query: route.query })
</script>

<template>
  <SharedListPage :title="t('payments.onlineOrders.title')" :description="t('payments.onlineOrders.hint')" data-testid="payment-orders-page">
    <SharedForbiddenState v-if="forbidden" :description="t('errors.forbidden')" />
    <SharedListCard v-else>
      <template #filters>
        <SharedFilterBar embedded class="w-full" :active-count="activeFilterCount" :disabled="!hydrated" @clear="clear">
          <SharedFilterField v-for="select in selects" :key="select.key" :label="select.label" :for="`payment-orders-${select.key}`">
            <USelect
              :id="`payment-orders-${select.key}`"
              class="w-full md:w-44"
              :model-value="select.value ?? ALL"
              :items="select.items"
              :disabled="!hydrated"
              :data-testid="`payment-orders-filter-${select.key}`"
              @update:model-value="update({ [select.key]: $event === ALL ? undefined : String($event) })"
            />
          </SharedFilterField>
        </SharedFilterBar>
      </template>
      <PaymentOrderTable
        :orders="items"
        :to-for="orderTo"
        :loading="query.isPending.value"
        :error="query.error.value"
        :empty-text="t(activeFilterCount ? 'payments.onlineOrders.noResults' : 'payments.onlineOrders.empty')"
        :empty-icon="activeFilterCount ? 'i-lucide-filter-x' : 'i-lucide-receipt-text'"
        @retry="query.refetch()"
      />
      <template v-if="!query.error.value && items.length" #footer>
        <SharedListFooter
          :count-label="t('payments.onlineOrders.footer', { shown: items.length, total }, total)"
          count-test-id="payment-orders-result-count"
          :page="filters.page"
          :pages="pages"
          :disabled="query.isFetching.value || !hydrated"
          @update:page="setPage"
        />
      </template>
    </SharedListCard>
  </SharedListPage>
</template>
