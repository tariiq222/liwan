<script setup lang="ts">
import PayDocumentSummary from '@/components/payments/PayDocumentSummary.vue'
import PayHeader from '@/components/payments/PayHeader.vue'
import PayOutcome from '@/components/payments/PayOutcome.vue'
import PayPanel from '@/components/payments/PayPanel.vue'
import StatementLoadError from '@/components/payments/StatementLoadError.vue'
import { isInvalidLink, payStatusView, statementInvoiceLinkOf, statementPagePath } from '@/composables/paymentPay'
import { usePayableDocument } from '@/composables/usePayableDocument'

// One invoice inside a statement portal: read it and pay it. The gateway's return lands here with `returned=1`, and the
// page then follows the invoice like the status page of a pay link does.
definePageMeta({ layout: false, access: 'public', key: route => route.fullPath })

const { t } = useI18n()
const route = useRoute()
const returned = route.query.returned === '1'
const { kind, link, windowOpen, data: payable, error, isError, isFetching, refetch } = usePayableDocument({
  settle: returned,
  target: () => statementInvoiceLinkOf(route.params.id, route.params.invoiceId, route.query.access_token),
})

const invalidLink = computed(() => !link.value || isInvalidLink(error.value))
const view = computed(() => (payable.value ? payStatusView(payable.value.status, windowOpen.value, payable.value.last_attempt_failed) : null))
// Back from the gateway, an invoice the credit covers may still be closed by the customer: the panel has the button.
const settleable = computed(() => payable.value !== undefined && 'settleable' in payable.value && payable.value.settleable)
const portalPath = computed(() => (link.value ? statementPagePath(link.value) : '/'))
const payPath = computed(() => (link.value?.kind === 'statement' ? statementPagePath(link.value, `invoices/${link.value.invoiceId}`) : '/'))
</script>

<template>
  <SharedStandalonePage>
    <template #header><PayHeader :title="t(returned ? 'payments.pay.statusTitle' : 'payments.pay.invoice.title')" :company="payable?.merchant ?? null" :document-number="payable?.number ?? null" /></template>
    <StatementLoadError v-if="invalidLink" :error="null" />
    <div v-else-if="kind && link && payable && view" class="grid gap-(--liwan-gap-card)">
      <PayDocumentSummary :kind="kind" :payable="payable" />
      <PayOutcome v-if="returned && !settleable" :kind="kind" :view="view" :fetching="isFetching" :pay-to="payPath" @refresh="() => refetch()" />
      <PayPanel v-else :kind="kind" :link="link" :payable="payable" :fetching="isFetching" :refetch="refetch" />
      <UButton :to="portalPath" color="neutral" variant="ghost" class="liwan-print-hide w-full justify-center" :label="t('payments.statement.back')" data-testid="statement-back" />
    </div>
    <StatementLoadError v-else-if="isError" :error="error" :fetching="isFetching" @retry="() => refetch()" />
    <SharedLoadingSkeleton v-else />
  </SharedStandalonePage>
</template>
