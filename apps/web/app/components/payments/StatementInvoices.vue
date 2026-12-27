<script setup lang="ts">
import type { StatementInvoice } from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import StatementLoadError from '@/components/payments/StatementLoadError.vue'
import { formatPayAmount, formatPayDate, statementPagePath, type StatementAddress } from '@/composables/paymentPay'
import { STATEMENT_PAGE_SIZE, useStatementInvoices } from '@/composables/useStatement'

// The customer's posted invoices in their statement portal: the open ones by due date, or all of them newest first.
// Every row opens the invoice, where a payable one is paid; the customer's credit is already off the amounts due.
const props = defineProps<{ address: StatementAddress; open?: boolean }>()
const { t, locale } = useI18n()

const page = ref(1)
const query = useStatementInvoices(() => props.address, () => props.open, page)
const items = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const pages = computed(() => Math.ceil(total.value / STATEMENT_PAGE_SIZE))

const TONES: Record<StatementInvoice['status'], StatusTone> = { payable: 'warning', processing: 'info', paid: 'success', covered: 'success', not_payable: 'neutral' }
const badge = (invoice: StatementInvoice) => (invoice.overdue
  ? { tone: 'destructive' as const, label: t('payments.statement.status.overdue') }
  : { tone: TONES[invoice.status], label: t(`payments.statement.status.${invoice.status}`) })
const money = (amount: number, currency: string) => `${formatPayAmount(amount, currency)} ${currency}`
</script>

<template>
  <SharedRecordSection :title="t(open ? 'payments.statement.openInvoices' : 'payments.statement.allInvoices')" :data-testid="open ? 'statement-open-invoices' : 'statement-invoices'">
    <StatementLoadError v-if="query.isError.value" :error="query.error.value" :fetching="query.isFetching.value" @retry="() => query.refetch()" />
    <SharedLoadingSkeleton v-else-if="!query.data.value" />
    <SharedEmptyState v-else-if="!items.length" compact :title="t(open ? 'payments.statement.noOpenInvoices' : 'payments.statement.noInvoices')" />
    <ul v-else class="grid gap-2">
      <SharedSubCard v-for="invoice in items" :key="invoice.id" as="li" class="grid gap-2">
        <div class="flex items-start justify-between gap-3">
          <div class="min-w-0">
            <p class="text-sm font-semibold text-highlighted"><bdi dir="ltr" class="tabular-nums">{{ invoice.number }}</bdi></p>
            <p class="text-xs text-muted">{{ formatPayDate(invoice.date, locale) }}</p>
            <p v-if="invoice.due_date" class="text-xs text-muted">{{ t('payments.statement.due', { date: formatPayDate(invoice.due_date, locale) }) }}</p>
          </div>
          <SharedStatusBadge size="sm" :tone="badge(invoice).tone" :label="badge(invoice).label" />
        </div>
        <div class="flex items-end justify-between gap-3">
          <div>
            <p class="font-semibold text-highlighted"><bdi dir="ltr" class="tabular-nums">{{ money(invoice.status === 'paid' ? invoice.amount_total : invoice.amount_due, invoice.currency) }}</bdi></p>
            <p v-if="invoice.status !== 'paid' && invoice.amount_due !== invoice.amount_total" class="text-xs text-muted">
              {{ t('payments.statement.ofTotal') }} <bdi dir="ltr" class="tabular-nums">{{ money(invoice.amount_total, invoice.currency) }}</bdi>
            </p>
            <p v-if="invoice.credit > 0" class="text-xs text-muted">
              {{ t('payments.pay.credit') }} <bdi dir="ltr" class="tabular-nums">{{ money(invoice.credit, invoice.currency) }}</bdi>
            </p>
          </div>
          <UButton
            :to="statementPagePath(address, `invoices/${invoice.id}`)"
            size="sm"
            :color="invoice.status === 'payable' ? 'primary' : 'neutral'"
            :variant="invoice.status === 'payable' ? 'solid' : 'outline'"
            :label="t(invoice.status === 'payable' ? 'payments.statement.pay' : 'payments.statement.view')"
            :aria-label="t(invoice.status === 'payable' ? 'payments.statement.payInvoice' : 'payments.statement.viewInvoice', { number: invoice.number })"
          />
        </div>
      </SharedSubCard>
    </ul>
    <SharedListFooter v-if="pages > 1" v-model:page="page" :pages="pages" :disabled="query.isFetching.value" :count-label="t('payments.statement.invoiceCount', { count: total }, total)" />
  </SharedRecordSection>
</template>
