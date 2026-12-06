<script setup lang="ts">
import PayDocumentSummary from '@/components/payments/PayDocumentSummary.vue'
import PayHeader from '@/components/payments/PayHeader.vue'
import { leaveForGateway } from '@/composables/gatewayRedirect'
import { formatPayAmount, isInvalidLink, optionKey, paymentMethodPresentation, startErrorKey } from '@/composables/paymentPay'
import { usePayableDocument, useStartPayment } from '@/composables/usePayableDocument'

// The public page a customer opens from the payment link of an invoice or an online order: no account, no session. The
// access token in the address is the only credential. Paying starts a transaction, remembers where to come back to, and
// sends the browser to the gateway.
definePageMeta({ layout: false, access: 'public' })

const { t } = useI18n()
const hydrated = useHydrated()
const { kind, link, data: payable, error, isError, isFetching, refetch } = usePayableDocument()
const start = useStartPayment()

// The words that name the document ("pay the invoice", "this order is paid") belong to its kind.
const text = (name: string) => t(`payments.pay.${kind.value}.${name}`)
const title = computed(() => (kind.value ? text('title') : t('payments.title')))

const invalidLink = computed(() => !link.value || isInvalidLink(error.value))
const options = computed(() => payable.value?.options ?? [])
const chosenKey = ref<string>()
const picked = computed(() => options.value.find(option => optionKey(option) === chosenKey.value) ?? options.value[0])
const radioItems = computed(() => options.value.map(option => {
  const presentation = paymentMethodPresentation(option.method)
  return {
    value: optionKey(option),
    label: presentation.labelKey ? t(presentation.labelKey) : option.method_name,
    description: presentation.hintKey ? t(presentation.hintKey) : undefined,
    icon: presentation.icon,
  }
}))
const formattedDue = computed(() => (payable.value ? `${formatPayAmount(payable.value.amount_due, payable.value.currency)} ${payable.value.currency}` : ''))

// The payer leaves the page after a successful start; the button stays busy until then.
const redirecting = ref(false)
const startError = ref<string | null>(null)

async function pay() {
  const option = picked.value
  if (!link.value || !option || !hydrated.value || start.isPending.value || redirecting.value) return
  startError.value = null
  try {
    const { redirect } = await start.mutateAsync({ link: link.value, option })
    redirecting.value = true
    leaveForGateway(link.value, redirect)
  } catch (cause) {
    redirecting.value = false
    const key = startErrorKey(link.value.kind, cause)
    startError.value = t(key ?? 'payments.pay.errors.failed')
    // The document may have been paid, cancelled or its link withdrawn meanwhile: read it again so the page tells the truth.
    if (key !== null || isInvalidLink(cause)) await refetch()
  }
}

// Pressing back from the gateway can restore this page from the browser's cache as it was left (busy): make it usable again.
useEventListener('pageshow', (event: PageTransitionEvent) => {
  if (!event.persisted) return
  redirecting.value = false
  void refetch()
})
</script>

<template>
  <SharedStandalonePage>
    <template #header><PayHeader :title="title" :company="payable?.merchant ?? null" :document-number="payable?.number ?? null" /></template>
    <UAlert v-if="invalidLink" role="alert" color="error" variant="subtle" icon="i-lucide-link-2-off" :title="t('payments.pay.states.invalidLink.title')" :description="t('payments.pay.states.invalidLink.body')" data-testid="pay-invalid" />
    <div v-else-if="kind && payable" class="grid gap-(--liwan-gap-card)">
      <PayDocumentSummary :kind="kind" :payable="payable" />
      <template v-if="payable.status === 'payable' && options.length">
        <URadioGroup
          v-if="radioItems.length > 1"
          :model-value="picked && optionKey(picked)"
          :items="radioItems"
          :legend="t('payments.pay.chooseMethod')"
          size="lg"
          variant="card"
          :disabled="!hydrated || redirecting"
          data-testid="pay-options"
          @update:model-value="chosenKey = String($event)"
        >
          <template #label="{ item }">
            <span class="inline-flex items-center gap-2">
              <UIcon :name="item.icon" class="size-4 shrink-0 text-muted" aria-hidden="true" />
              <span>{{ item.label }}</span>
            </span>
          </template>
        </URadioGroup>
        <SharedSubCard v-else-if="radioItems[0]" tone="tinted" class="flex items-center gap-3" data-testid="pay-single-option">
          <UIcon :name="radioItems[0].icon" class="size-5 shrink-0 text-primary" aria-hidden="true" />
          <div class="min-w-0">
            <p class="text-xs text-muted">{{ t('payments.pay.selectedMethod') }}</p>
            <p class="text-sm font-medium text-highlighted">{{ radioItems[0].label }}</p>
            <p v-if="radioItems[0].description" class="text-xs text-muted">{{ radioItems[0].description }}</p>
          </div>
        </SharedSubCard>
        <UAlert v-if="startError" role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="startError" data-testid="pay-start-error" />
        <UButton size="xl" class="w-full justify-center" icon="i-lucide-lock" :loading="start.isPending.value || redirecting" :disabled="!hydrated || !picked" data-testid="pay-submit" @click="pay">
          <template v-if="redirecting">{{ t('payments.pay.redirecting') }}</template>
          <i18n-t v-else keypath="payments.pay.submitAmount" tag="span">
            <template #amount><bdi dir="ltr" class="tabular-nums">{{ formattedDue }}</bdi></template>
          </i18n-t>
        </UButton>
        <p class="text-center text-xs text-muted">{{ t('payments.pay.secure') }}</p>
      </template>
      <UAlert v-else-if="payable.status === 'payable'" role="status" color="warning" variant="subtle" icon="i-lucide-credit-card" :title="text('states.noOptions.title')" :description="text('states.noOptions.body')" data-testid="pay-no-options" />
      <UAlert v-else-if="payable.status === 'paid'" role="status" color="success" variant="subtle" icon="i-lucide-circle-check" :title="text('states.paid.title')" :description="text('states.paid.body')" data-testid="pay-paid" />
      <template v-else-if="payable.status === 'processing'">
        <UAlert role="status" color="info" variant="subtle" icon="i-lucide-clock" :title="t('payments.pay.states.processing.title')" :description="t('payments.pay.states.processing.body')" data-testid="pay-processing" />
        <UButton type="button" color="neutral" variant="outline" size="lg" class="w-full justify-center" icon="i-lucide-refresh-cw" :loading="isFetching" :disabled="!hydrated" :label="t('payments.pay.refresh')" data-testid="pay-refresh" @click="() => refetch()" />
      </template>
      <UAlert v-else role="status" color="warning" variant="subtle" icon="i-lucide-ban" :title="text('states.notPayable.title')" :description="text('states.notPayable.body')" data-testid="pay-not-payable" />
    </div>
    <div v-else-if="isError" class="grid gap-(--liwan-gap-card)">
      <UAlert role="alert" color="warning" variant="subtle" icon="i-lucide-cloud-off" :title="text('states.unavailable.title')" :description="text('states.unavailable.body')" data-testid="pay-unavailable" />
      <UButton type="button" color="neutral" variant="outline" size="lg" class="w-full justify-center" icon="i-lucide-refresh-cw" :loading="isFetching" :disabled="!hydrated" :label="t('payments.pay.retry')" data-testid="pay-retry" @click="() => refetch()" />
    </div>
    <SharedLoadingSkeleton v-else />
  </SharedStandalonePage>
</template>
