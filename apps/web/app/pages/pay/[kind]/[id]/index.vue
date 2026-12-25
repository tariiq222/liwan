<script setup lang="ts">
import PayDocumentSummary from '@/components/payments/PayDocumentSummary.vue'
import PayHeader from '@/components/payments/PayHeader.vue'
import PayPanel from '@/components/payments/PayPanel.vue'
import { isInvalidLink } from '@/composables/paymentPay'
import { usePayableDocument } from '@/composables/usePayableDocument'

// The public page a customer opens from the payment link of an invoice or an online order: no account, no session. The
// access token in the address is the only credential.
definePageMeta({ layout: false, access: 'public' })

const { t } = useI18n()
const hydrated = useHydrated()
const { kind, link, data: payable, error, isError, isFetching, refetch } = usePayableDocument()

// The words that name the document ("pay the invoice", "this order is paid") belong to its kind.
const text = (name: string) => t(`payments.pay.${kind.value}.${name}`)
const title = computed(() => (kind.value ? text('title') : t('payments.title')))

const invalidLink = computed(() => !link.value || isInvalidLink(error.value))
</script>

<template>
  <SharedStandalonePage>
    <template #header><PayHeader :title="title" :company="payable?.merchant ?? null" :document-number="payable?.number ?? null" /></template>
    <UAlert v-if="invalidLink" role="alert" color="error" variant="subtle" icon="i-lucide-link-2-off" :title="t('payments.pay.states.invalidLink.title')" :description="t('payments.pay.states.invalidLink.body')" data-testid="pay-invalid" />
    <div v-else-if="kind && link && payable" class="grid gap-(--liwan-gap-card)">
      <PayDocumentSummary :kind="kind" :payable="payable" />
      <PayPanel :kind="kind" :link="link" :payable="payable" :fetching="isFetching" :refetch="refetch" />
    </div>
    <div v-else-if="isError" class="grid gap-(--liwan-gap-card)">
      <UAlert role="alert" color="warning" variant="subtle" icon="i-lucide-cloud-off" :title="text('states.unavailable.title')" :description="text('states.unavailable.body')" data-testid="pay-unavailable" />
      <UButton type="button" color="neutral" variant="outline" size="lg" class="w-full justify-center" icon="i-lucide-refresh-cw" :loading="isFetching" :disabled="!hydrated" :label="t('payments.pay.retry')" data-testid="pay-retry" @click="() => refetch()" />
    </div>
    <SharedLoadingSkeleton v-else />
  </SharedStandalonePage>
</template>
