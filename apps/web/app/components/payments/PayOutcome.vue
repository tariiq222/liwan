<script setup lang="ts">
import type { PayDocumentKind } from '@liwan/contracts'
import type { PayStatusView } from '@/composables/paymentPay'

// What a payer back from the gateway is told: paid, covered by their credit, on its way, received and under review, being checked, or not paid with the way to try again.
const props = defineProps<{
  kind: PayDocumentKind
  view: PayStatusView
  fetching: boolean
  /** The page that pays the document again. */
  payTo: string
}>()
defineEmits<{ refresh: [] }>()

const { t } = useI18n()
const hydrated = useHydrated()
const text = (name: string) => t(`payments.pay.${props.kind}.${name}`)
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)">
    <UAlert v-if="view === 'paid'" role="status" color="success" variant="subtle" icon="i-lucide-circle-check" :title="text('states.paid.title')" :description="text('states.paid.body')" data-testid="pay-status-paid" />
    <UAlert v-else-if="view === 'covered'" role="status" color="success" variant="subtle" icon="i-lucide-circle-check" :title="t('payments.pay.states.covered.title')" :description="t('payments.pay.states.covered.body')" data-testid="pay-status-covered" />
    <template v-else-if="view === 'processing'">
      <UAlert role="status" color="info" variant="subtle" icon="i-lucide-clock" :title="t('payments.pay.states.processing.title')" :description="t('payments.pay.states.processing.body')" data-testid="pay-status-processing" />
      <UButton type="button" color="neutral" variant="outline" size="lg" class="w-full justify-center" icon="i-lucide-refresh-cw" :loading="fetching" :disabled="!hydrated" :label="t('payments.pay.refresh')" data-testid="pay-status-refresh" @click="$emit('refresh')" />
    </template>
    <UAlert v-else-if="view === 'underReview'" role="status" color="info" variant="subtle" icon="i-lucide-clock" :title="t('payments.pay.states.underReview.title')" :description="t('payments.pay.states.underReview.body')" data-testid="pay-status-under-review" />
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
</template>
