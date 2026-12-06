<script setup lang="ts">
import PayDocumentSummary from '@/components/payments/PayDocumentSummary.vue'
import PayHeader from '@/components/payments/PayHeader.vue'
import { isInvalidLink, payStatusView } from '@/composables/paymentPay'
import { usePayableDocument } from '@/composables/usePayableDocument'

// Where the gateway's return lands the payer. The confirmation can trail the return by a few seconds, so for one
// minute the invoice or order is re-read while it is still payable (not confirmed yet) or processing; if the gateway
// already reported a cancelled or failed attempt (`last_attempt_failed`), the page stops polling at once so the payer
// can retry immediately without waiting a full minute.
definePageMeta({ layout: false, access: 'public' })

const { t } = useI18n()
const hydrated = useHydrated()
const { kind, link, windowOpen, data: payable, error, isError, isFetching, refetch } = usePayableDocument({ settle: true })

const text = (name: string) => t(`payments.pay.${kind.value}.${name}`)
const invalidLink = computed(() => !link.value || isInvalidLink(error.value))
const view = computed(() => (payable.value ? payStatusView(payable.value.status, windowOpen.value, payable.value.last_attempt_failed) : null))
const payTo = computed(() => (link.value ? { path: `/pay/${link.value.kind}/${link.value.id}`, query: { access_token: link.value.token } } : '/'))
</script>

<template>
  <SharedStandalonePage>
    <template #header><PayHeader :title="t('payments.pay.statusTitle')" :company="payable?.merchant ?? null" :document-number="payable?.number ?? null" /></template>
    <UAlert v-if="invalidLink" role="alert" color="error" variant="subtle" icon="i-lucide-link-2-off" :title="t('payments.pay.states.invalidLink.title')" :description="t('payments.pay.states.invalidLink.body')" data-testid="pay-invalid" />
    <div v-else-if="kind && payable && view" class="grid gap-(--liwan-gap-card)">
      <PayDocumentSummary :kind="kind" :payable="payable" />
      <UAlert v-if="view === 'paid'" role="status" color="success" variant="subtle" icon="i-lucide-circle-check" :title="text('states.paid.title')" :description="text('states.paid.body')" data-testid="pay-status-paid" />
      <template v-else-if="view === 'processing'">
        <UAlert role="status" color="info" variant="subtle" icon="i-lucide-clock" :title="t('payments.pay.states.processing.title')" :description="t('payments.pay.states.processing.body')" data-testid="pay-status-processing" />
        <UButton type="button" color="neutral" variant="outline" size="lg" class="w-full justify-center" icon="i-lucide-refresh-cw" :loading="isFetching" :disabled="!hydrated" :label="t('payments.pay.refresh')" data-testid="pay-status-refresh" @click="() => refetch()" />
      </template>
      <SharedSubCard v-else-if="view === 'confirming'" tone="tinted" role="status" class="flex flex-col items-center gap-3 py-6 text-center" data-testid="pay-status-confirming">
        <SharedSaduLoader variant="mark" :label="t('payments.status.confirming.title')" />
        <p class="text-sm font-semibold text-highlighted">{{ t('payments.status.confirming.title') }}</p>
        <p class="text-sm text-muted">{{ t('payments.status.confirming.body') }}</p>
      </SharedSubCard>
      <template v-else-if="view === 'notPaid'">
        <UAlert role="status" color="warning" variant="subtle" icon="i-lucide-circle-alert" :title="t('payments.status.notPaid.title')" :description="t('payments.status.notPaid.body')" data-testid="pay-status-not-paid" />
        <UButton :to="payTo" size="xl" class="w-full justify-center" icon="i-lucide-rotate-ccw" :label="t('payments.status.tryAgain')" data-testid="pay-try-again" />
      </template>
      <UAlert v-else role="status" color="warning" variant="subtle" icon="i-lucide-ban" :title="text('states.notPayable.title')" :description="text('states.notPayable.body')" data-testid="pay-status-not-payable" />
    </div>
    <div v-else-if="isError" class="grid gap-(--liwan-gap-card)">
      <UAlert role="alert" color="warning" variant="subtle" icon="i-lucide-cloud-off" :title="text('states.unavailable.title')" :description="text('states.unavailable.body')" data-testid="pay-unavailable" />
      <UButton type="button" color="neutral" variant="outline" size="lg" class="w-full justify-center" icon="i-lucide-refresh-cw" :loading="isFetching" :disabled="!hydrated" :label="t('payments.pay.retry')" data-testid="pay-retry" @click="() => refetch()" />
    </div>
    <SharedLoadingSkeleton v-else />
  </SharedStandalonePage>
</template>
