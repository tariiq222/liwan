<script setup lang="ts">
import { CUSTOMER_INVOICE_MAX_PAGE } from '@liwan/commercial-contracts'
import type { TableColumn } from '@nuxt/ui'
import { invoiceStatusBadge } from '@liwan/commercial-ui/app/utils/commercialBadges'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { formatSubscriptionMoney, INVOICES_LIST_PATH } from '@/utils/subscription'
import { listLocation, safeListReturnTo, useLastPageClamp, useRouteListFilters } from '@/composables/useRouteListFilters'
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
const { t, locale } = useI18n(); const api = useSubscriptionApi(); const { can } = useCustomerCapabilities()
const allowed = computed(() => can('billing.read'))
const PAGE_SIZE = 50
const { hydrated, filterQuery, page: requestedPage, update } = useRouteListFilters({ fallbackPath: () => INVOICES_LIST_PATH, safeReturnTo: value => safeListReturnTo(INVOICES_LIST_PATH, value) })
const page = computed(() => Math.min(requestedPage.value, CUSTOMER_INVOICE_MAX_PAGE))
const { data, error, pending, refresh } = await useAsyncData('subscription:invoices', () => api.invoices({ page: page.value, limit: PAGE_SIZE }), { immediate: allowed.value, watch: [page] })
const items = computed(() => data.value?.items ?? [])
const total = computed(() => data.value?.total ?? 0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))
// After hydration only: replacing the route during the server render would leave the two renders on different pages.
useLastPageClamp({ page: () => page.value, total: () => hydrated.value ? data.value?.total : undefined, pageSize: PAGE_SIZE })
definePageMeta({ middleware: 'customer-commercial' })

// An invoice and its printable page return to the list page they were opened from.
const returnTo = computed(() => listLocation(INVOICES_LIST_PATH, ['page'], filterQuery.value))
const invoiceTo = (inv: (typeof items.value)[number]) => ({ path: `/subscription/invoices/${encodeURIComponent(inv.id)}`, query: { returnTo: returnTo.value } })
const printTo = (inv: (typeof items.value)[number]) => ({ path: `/subscription/invoices/print/${encodeURIComponent(inv.id)}`, query: { returnTo: returnTo.value } })
const printLabel = (inv: (typeof items.value)[number]) => t('subscription.invoices.print.rowAction', { number: inv.number ?? inv.id })
const periodText = (inv: (typeof items.value)[number]) => t('subscription.pay.periodRange', {
  start: formatDate(inv.period_start, 'Asia/Riyadh') || inv.period_start,
  end: formatDate(inv.period_end, 'Asia/Riyadh') || inv.period_end,
})

const columns = computed<TableColumn<(typeof items.value)[number]>[]>(() => [
  { id: 'number', header: t('commercial.invoice.number'), meta: { class: { th: 'min-w-40', td: 'max-w-0' } } },
  { id: 'period', header: t('commercial.invoice.period'), meta: { class: { th: 'w-52', td: 'w-52 whitespace-nowrap' } } },
  { id: 'status', header: t('commercial.invoice.status'), meta: { class: { th: 'w-32', td: 'w-32 whitespace-nowrap' } } },
  { id: 'total', header: t('commercial.invoice.total'), meta: { class: { th: 'w-36', td: 'w-36 whitespace-nowrap' } } },
  { id: 'download', header: t('subscription.invoices.print.download'), meta: { class: { th: 'w-20 text-end', td: 'w-20 whitespace-nowrap text-end' } } },
])
</script>
<template>
<SharedListPage :title="t('subscription.invoices.title')" back-to="/subscription">

<SharedForbiddenState v-if="!allowed" />
<SharedListCard v-if="allowed">
<SharedDataTable bare :rows="items" :columns="columns" row-key="id" :row-to="invoiceTo" :loading="pending" :error="error" :empty-text="t('subscription.invoices.empty')" :caption="t('subscription.invoices.title')" @retry="refresh">
  <template #number-cell="{ row: { original: inv } }"><NuxtLink :to="invoiceTo(inv)" data-testid="invoice-row" class="block min-w-0 truncate font-medium hover:underline">{{ inv.number ?? inv.id }}</NuxtLink></template>
  <template #period-cell="{ row: { original: inv } }"><span class="tabular-nums">{{ periodText(inv) }}</span></template>
  <template #status-cell="{ row: { original: inv } }"><SharedStatusBadge  :tone="invoiceStatusBadge(inv.status, 'commercial.invoice.statuses').tone" :label="invoiceStatusBadge(inv.status, 'commercial.invoice.statuses').labelKey ? t(invoiceStatusBadge(inv.status, 'commercial.invoice.statuses').labelKey) : inv.status" /></template>
  <template #total-cell="{ row: { original: inv } }"><bdi dir="ltr" class="font-semibold tabular-nums">{{ formatSubscriptionMoney(inv.total,locale) }}</bdi></template>
  <template #download-cell="{ row: { original: inv } }"><UButton color="neutral" variant="ghost" size="sm" icon="i-lucide-file-down" :to="printTo(inv)" :aria-label="printLabel(inv)" data-testid="invoice-row-download" @click.stop /></template>
  <template #mobile-row="{ row: inv }">
    <div class="flex min-w-0 flex-1 flex-col gap-1.5">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <NuxtLink data-testid="invoice-row" :to="invoiceTo(inv)" class="font-medium hover:underline">{{ inv.number ?? inv.id }}</NuxtLink>
        <SharedStatusBadge :tone="invoiceStatusBadge(inv.status, 'commercial.invoice.statuses').tone" :label="invoiceStatusBadge(inv.status, 'commercial.invoice.statuses').labelKey ? t(invoiceStatusBadge(inv.status, 'commercial.invoice.statuses').labelKey) : inv.status" />
      </div>
      <div class="flex flex-wrap items-center justify-between gap-2">
        <span class="text-sm text-muted tabular-nums">{{ periodText(inv) }}</span>
        <span class="inline-flex items-center gap-1">
          <bdi dir="ltr" class="font-semibold tabular-nums">{{ formatSubscriptionMoney(inv.total, locale) }}</bdi>
          <UButton color="neutral" variant="ghost" size="sm" icon="i-lucide-file-down" :to="printTo(inv)" :aria-label="printLabel(inv)" data-testid="invoice-row-download" @click.stop />
        </span>
      </div>
    </div>
  </template>
  <template #footer><SharedListFooter :count-label="t('subscription.invoices.count', { count: total }, total)" :page="page" :pages="pages" :disabled="!hydrated || pending" @update:page="value => update({ page: value > 1 ? String(value) : undefined })" /></template>
</SharedDataTable>
</SharedListCard>
</SharedListPage>
</template>
