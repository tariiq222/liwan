<script setup lang="ts">
import StatementLoadError from '@/components/payments/StatementLoadError.vue'
import { formatPayAmount, formatPayDate, type StatementAddress } from '@/composables/paymentPay'
import { STATEMENT_PAGE_SIZE, useStatementPayments } from '@/composables/useStatement'

// What the customer paid, and what was given back to them, newest first.
const props = defineProps<{ address: StatementAddress }>()
const { t, locale } = useI18n()

const page = ref(1)
const query = useStatementPayments(() => props.address, page)
const items = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const pages = computed(() => Math.ceil(total.value / STATEMENT_PAGE_SIZE))
</script>

<template>
  <SharedRecordSection :title="t('payments.statement.payments')" data-testid="statement-payments">
    <StatementLoadError v-if="query.isError.value" :error="query.error.value" :fetching="query.isFetching.value" @retry="() => query.refetch()" />
    <SharedLoadingSkeleton v-else-if="!query.data.value" />
    <SharedEmptyState v-else-if="!items.length" compact :title="t('payments.statement.noPayments')" />
    <ul v-else class="grid gap-2">
      <SharedSubCard v-for="(payment, index) in items" :key="`${payment.reference}-${index}`" as="li" class="grid gap-1">
        <div class="flex items-start justify-between gap-3">
          <p class="min-w-0 break-words text-sm font-semibold text-highlighted"><bdi dir="ltr" class="tabular-nums">{{ payment.reference }}</bdi></p>
          <p class="shrink-0 font-semibold text-highlighted"><bdi dir="ltr" class="tabular-nums">{{ formatPayAmount(payment.amount, payment.currency) }} {{ payment.currency }}</bdi></p>
        </div>
        <p class="text-xs text-muted">
          {{ formatPayDate(payment.date, locale) }} · {{ t(`payments.statement.kind.${payment.kind}`) }}<template v-if="payment.online"> · {{ t('payments.statement.online') }}</template>
        </p>
        <p v-if="payment.invoice_numbers.length" class="text-xs text-muted">
          {{ t('payments.statement.forInvoices') }}
          <template v-for="(number, position) in payment.invoice_numbers" :key="number"><template v-if="position">، </template><bdi dir="ltr" class="tabular-nums">{{ number }}</bdi></template>
        </p>
      </SharedSubCard>
    </ul>
    <SharedListFooter v-if="pages > 1" v-model:page="page" :pages="pages" :disabled="query.isFetching.value" :count-label="t('payments.statement.paymentCount', { count: total }, total)" />
  </SharedRecordSection>
</template>
