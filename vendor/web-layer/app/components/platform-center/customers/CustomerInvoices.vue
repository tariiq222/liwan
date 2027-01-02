<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { FinanceInvoiceListSchema, FinancePaymentListSchema, type FinanceInvoice, type FinancePayment } from '@liwan/contracts'
import { formatLiwanDate } from '@liwan/ui/app/composables/calendarDate'
import type { TableColumn } from '@nuxt/ui'
import { formatCurrency } from '@/utils/formatCurrency'
import { profileInvoiceQueryKey, profileReadPages, type ProfileSource } from './profileData'

const props = defineProps<{ customerId: number }>()
const emit = defineEmits<{ invoices: [source: ProfileSource<FinanceInvoice> | null] }>()
const { t, locale } = useI18n()
const { can } = useAccess()
const { $api } = useApi()
const invoicesAllowed = computed(() => can('finance.invoices.read'))
const paymentsAllowed = computed(() => can('finance.payments.read'))
const invoices = useQuery({
  queryKey: computed(() => invoicesAllowed.value ? profileInvoiceQueryKey(props.customerId) : ['platform-center', 'customer-invoices', props.customerId, false]), enabled: invoicesAllowed,
  queryFn: ({ signal }) => profileReadPages((path, query) => $api(path, { query, signal }), '/api/v1/finance/invoices', FinanceInvoiceListSchema, { partner_id: props.customerId, move_type: 'out_invoice' }, props.customerId, row => row.partner?.id),
})
const payments = useQuery({
  queryKey: computed(() => ['platform-center', 'customer-payments', props.customerId, paymentsAllowed.value]), enabled: paymentsAllowed,
  queryFn: ({ signal }) => profileReadPages((path, query) => $api(path, { query, signal }), '/api/v1/finance/payments', FinancePaymentListSchema, { partner_id: props.customerId, payment_type: 'inbound' }, props.customerId, row => row.partner?.id),
})
watch([invoicesAllowed, invoices.data, invoices.error], () => emit('invoices', invoicesAllowed.value && !invoices.error.value ? invoices.data.value ?? null : null), { immediate: true })
const invoicePage = ref(1)
const paymentPage = ref(1)
const size = 10
const invoiceRows = computed(() => invoicesAllowed.value && !invoices.error.value ? invoices.data.value?.items ?? [] : [])
const paymentRows = computed(() => paymentsAllowed.value && !payments.error.value ? payments.data.value?.items ?? [] : [])
const invoicePages = computed(() => Math.max(1, Math.ceil(invoiceRows.value.length / size)))
const paymentPages = computed(() => Math.max(1, Math.ceil(paymentRows.value.length / size)))
watch(invoicePages, value => { invoicePage.value = Math.min(invoicePage.value, value) })
watch(paymentPages, value => { paymentPage.value = Math.min(paymentPage.value, value) })
const invoiceTo = (row: FinanceInvoice) => `/finance/sales/invoices/${row.id}`
const paymentTo = (row: FinancePayment) => `/finance/payments/${row.id}`
const documentLabel = (name: string | null) => t('platformCenterCustomers.documentNewTab', { name: name ?? t('platformCenterCustomers.draft') })
const invoiceName = (row: FinanceInvoice) => row.state === 'draft' || !row.name ? t('platformCenterCustomers.draftNumber', { id: row.id }) : row.name
const invoiceColumns = computed<TableColumn<FinanceInvoice>[]>(() => [
  { accessorKey: 'name', header: t('platformCenterCustomers.number') },
  { accessorKey: 'invoice_date', header: t('platformCenterCustomers.date') },
  { accessorKey: 'amount_total', header: t('platformCenterCustomers.amount') },
  { accessorKey: 'amount_residual', header: t('platformCenterCustomers.remaining') },
  { accessorKey: 'payment_state', header: t('platformCenterCustomers.status') },
])
const paymentColumns = computed<TableColumn<FinancePayment>[]>(() => [
  { accessorKey: 'name', header: t('platformCenterCustomers.number') },
  { accessorKey: 'date', header: t('platformCenterCustomers.date') },
  { accessorKey: 'amount', header: t('platformCenterCustomers.amount') },
  { accessorKey: 'state', header: t('platformCenterCustomers.status') },
])
const money = (amount: number, currency: string) => formatCurrency(amount, currency, locale.value)
</script>

<template>
  <SharedRecordSection v-if="invoicesAllowed || paymentsAllowed" :title="t('platformCenterCustomers.finance')">
    <div class="space-y-4">
      <SharedRecordSection v-if="invoicesAllowed" variant="list" :title="t('platformCenterCustomers.invoices')">
        <UAlert v-if="invoices.data.value && !invoices.data.value.complete" color="warning" variant="soft" :title="t('platformCenterCustomers.partial')" />
        <SharedDataTable bare :rows="invoiceRows.slice((invoicePage - 1) * size, invoicePage * size)" :columns="invoiceColumns" row-key="id" :loading="invoices.isPending.value" :error="invoices.error.value" :caption="t('platformCenterCustomers.invoices')" :empty-text="t('platformCenterCustomers.noInvoices')" @retry="invoices.refetch()">
          <template #name-cell="{ row }"><NuxtLink :to="invoiceTo(row.original)" target="_blank" rel="noopener noreferrer" :aria-label="documentLabel(invoiceName(row.original))" class="font-semibold text-highlighted hover:underline"><bdi>{{ invoiceName(row.original) }}</bdi></NuxtLink></template>
          <template #invoice_date-cell="{ row }">{{ formatLiwanDate(row.original.invoice_date) }}</template>
          <template #amount_total-cell="{ row }">{{ money(row.original.amount_total, row.original.currency) }}</template>
          <template #amount_residual-cell="{ row }">{{ money(row.original.amount_residual, row.original.currency) }}</template>
          <template #payment_state-cell="{ row }">{{ t(`platformCenterCustomers.invoiceStates.${row.original.payment_state}`) }}</template>
          <template #mobile-row="{ row }"><NuxtLink :to="invoiceTo(row)" target="_blank" rel="noopener noreferrer" :aria-label="documentLabel(invoiceName(row))" class="font-semibold text-highlighted hover:underline">{{ invoiceName(row) }}</NuxtLink><div class="mt-2 flex flex-wrap justify-between gap-2 text-sm"><span>{{ formatLiwanDate(row.invoice_date) }}</span><span>{{ money(row.amount_total, row.currency) }}</span><span>{{ t(`platformCenterCustomers.invoiceStates.${row.payment_state}`) }}</span></div><div class="mt-1 text-sm text-muted">{{ t('platformCenterCustomers.remaining') }}: {{ money(row.amount_residual, row.currency) }}</div></template>
          <template v-if="invoiceRows.length" #footer><SharedListFooter :count-label="t('platformCenterCustomers.loaded', { count: invoiceRows.length }, invoiceRows.length)" :page="invoicePage" :pages="invoicePages" @update:page="invoicePage = $event" /></template>
        </SharedDataTable>
      </SharedRecordSection>
      <SharedRecordSection v-if="paymentsAllowed" variant="list" :title="t('platformCenterCustomers.payments')">
        <UAlert v-if="payments.data.value && !payments.data.value.complete" color="warning" variant="soft" :title="t('platformCenterCustomers.partial')" />
        <SharedDataTable bare :rows="paymentRows.slice((paymentPage - 1) * size, paymentPage * size)" :columns="paymentColumns" row-key="id" :loading="payments.isPending.value" :error="payments.error.value" :caption="t('platformCenterCustomers.payments')" :empty-text="t('platformCenterCustomers.noPayments')" @retry="payments.refetch()">
          <template #name-cell="{ row }"><NuxtLink :to="paymentTo(row.original)" target="_blank" rel="noopener noreferrer" :aria-label="documentLabel(row.original.name)" class="font-semibold text-highlighted hover:underline"><bdi>{{ row.original.name ?? t('platformCenterCustomers.draft') }}</bdi></NuxtLink></template>
          <template #date-cell="{ row }">{{ formatLiwanDate(row.original.date) }}</template>
          <template #amount-cell="{ row }">{{ money(row.original.amount, row.original.currency) }}</template>
          <template #state-cell="{ row }">{{ t(`platformCenterCustomers.paymentStates.${row.original.state}`) }}</template>
          <template #mobile-row="{ row }"><NuxtLink :to="paymentTo(row)" target="_blank" rel="noopener noreferrer" :aria-label="documentLabel(row.name)" class="font-semibold text-highlighted hover:underline">{{ row.name ?? t('platformCenterCustomers.draft') }}</NuxtLink><div class="mt-2 flex flex-wrap justify-between gap-2 text-sm"><span>{{ formatLiwanDate(row.date) }}</span><span>{{ money(row.amount, row.currency) }}</span><span>{{ t(`platformCenterCustomers.paymentStates.${row.state}`) }}</span></div></template>
          <template v-if="paymentRows.length" #footer><SharedListFooter :count-label="t('platformCenterCustomers.loaded', { count: paymentRows.length }, paymentRows.length)" :page="paymentPage" :pages="paymentPages" @update:page="paymentPage = $event" /></template>
        </SharedDataTable>
      </SharedRecordSection>
    </div>
  </SharedRecordSection>
</template>
