<script setup lang="ts">
import type { SalesPublicPayment } from '@liwan/contracts'
import { isolateLtr } from '@liwan/ui/app/utils/formatDate'
import { formatCurrency } from '@/utils/formatCurrency'

// What the holder of a quotation link can do about its payment, when the sender asked for payment before the order is
// confirmed: pay now (a link to the pay page, which has its own authorization), sign first, wait for a payment that is
// on its way (with a way to read it again), or nothing. The pay page itself takes the payment; this only says how much and
// where. A payment that arrived but did not confirm the order yet is `received`; when the customer still has to sign, the
// signature (or, with none asked, the acceptance) is the step that remains. When acceptance is still open alongside a
// payable payment, this card steps down to `panel` with a secondary button so strictly one `action` card sits on screen.
// The container is always there and polite, so a change of state is announced; a null payment leaves it empty.
const props = defineProps<{ payment: SalesPublicPayment | null; refreshing?: boolean; signFirst?: boolean; acceptFirst?: boolean }>()
const emit = defineEmits<{ refresh: [] }>()
const { t, locale } = useI18n()
const hydrated = useHydrated()
const amount = computed(() => (props.payment ? formatCurrency(props.payment.amount, props.payment.currency, locale.value) : ''))
const amountIsolated = computed(() => isolateLtr(amount.value))
const whole = computed(() => props.payment?.percent === 100)

// The line a received payment shows: sign, accept, or wait for the confirmation.
const receivedBody = computed(() => (props.signFirst ? 'signBody' : props.acceptFirst ? 'acceptBody' : 'body'))
const NOTICE: Partial<Record<SalesPublicPayment['state'], { color: 'info' | 'success' | 'warning'; icon: string }>> = {
  awaiting_signature: { color: 'info', icon: 'i-lucide-pen-line' },
  processing: { color: 'info', icon: 'i-lucide-loader' },
  paid: { color: 'success', icon: 'i-lucide-circle-check' },
  received: { color: 'success', icon: 'i-lucide-circle-check' },
  unavailable: { color: 'warning', icon: 'i-lucide-credit-card' },
}
// A state with no notice here (the contract's list may grow) renders nothing.
const notice = computed(() => (props.payment && props.payment.state !== 'payable' ? NOTICE[props.payment.state] ?? null : null))
</script>

<template>
  <div id="quote-payment" role="status" aria-live="polite" class="empty:hidden" data-testid="quote-live-region">
    <SharedRecordSection
      v-if="props.payment && props.payment.state === 'payable' && props.payment.pay_url"
      :variant="props.acceptFirst ? 'panel' : 'action'"
      :title="t('sales.quote.payment.title')"
      data-testid="quote-payment"
    >
      <i18n-t
        :keypath="whole ? 'sales.quote.payment.hintFull' : 'sales.quote.payment.hintPercent'"
        tag="p"
        class="mb-4 text-sm text-default"
        data-testid="quote-payment-hint"
      >
        <template #amount><bdi dir="ltr" class="tabular-nums">{{ amount }}</bdi></template>
        <template #percent><bdi dir="ltr" class="tabular-nums">{{ props.payment.percent }}</bdi></template>
      </i18n-t>
      <UButton
        size="lg"
        :color="props.acceptFirst ? 'neutral' : 'primary'"
        :variant="props.acceptFirst ? 'outline' : 'solid'"
        icon="i-lucide-credit-card"
        :to="props.payment.pay_url"
        data-testid="quote-pay"
      >
        <i18n-t keypath="sales.quote.payment.pay" tag="span">
          <template #amount><bdi dir="ltr" class="tabular-nums">{{ amount }}</bdi></template>
        </i18n-t>
      </UButton>
    </SharedRecordSection>
    <UAlert v-else-if="props.payment && notice" :color="notice.color" variant="subtle" :icon="notice.icon" :title="t(`sales.quote.payment.states.${props.payment.state}.title`)" :description="t(`sales.quote.payment.states.${props.payment.state}.${props.payment.state === 'received' ? receivedBody : 'body'}`, { amount: amountIsolated })" :data-testid="`quote-payment-${props.payment.state}`">
      <template v-if="props.payment.state === 'processing' || props.payment.state === 'received'" #actions>
        <UButton type="button" color="neutral" variant="outline" size="sm" icon="i-lucide-refresh-cw" :disabled="!hydrated" :loading="props.refreshing" :label="t('sales.quote.payment.refresh')" data-testid="quote-payment-refresh" @click="emit('refresh')" />
      </template>
    </UAlert>
  </div>
</template>
