<script setup lang="ts">
import type { SalesPublicQuotation } from '@liwan/contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { COMPANY_TIME_ZONE } from '@/utils/companyDay'
import { quoteView, type QuoteView } from '@/composables/sales/salesQuote'

// What became of a quotation the customer cannot answer now: they accepted or declined it, the sender confirmed or
// cancelled it, it expired, or the sender did not offer an online answer. An open quotation shows `SalesQuoteAnswer`.
const props = defineProps<{ quote: SalesPublicQuotation }>()
const emit = defineEmits<{ goToPayment: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()

const STATUS: Record<Exclude<QuoteView, 'open'>, { color: 'success' | 'neutral' | 'warning' | 'info'; icon: string }> = {
  accepted: { color: 'success', icon: 'i-lucide-circle-check' },
  declined: { color: 'neutral', icon: 'i-lucide-circle-x' },
  confirmed: { color: 'success', icon: 'i-lucide-circle-check' },
  cancelled: { color: 'neutral', icon: 'i-lucide-ban' },
  expired: { color: 'warning', icon: 'i-lucide-clock' },
  notOffered: { color: 'info', icon: 'i-lucide-info' },
}
const view = computed(() => quoteView(props.quote))
const status = computed(() => (view.value === 'open' ? null : STATUS[view.value]))
// An accepted quotation the sender's setting already turned into an order says so.
const key = computed(() => (view.value === 'accepted' && props.quote.state === 'confirmed' ? 'acceptedConfirmed' : view.value))
const answeredOn = computed(() => (props.quote.answered_at ? formatDate(props.quote.answered_at, COMPANY_TIME_ZONE) : null))
// Post-acceptance/post-signature payment still required before the order is confirmed.
const needsPayment = computed(() => view.value === 'accepted' && props.quote.payment?.state === 'payable')
</script>

<template>
  <UAlert v-if="status" role="status" :color="status.color" variant="subtle" :icon="status.icon" :title="t(`sales.quote.states.${key}.title`)" :data-testid="`quote-${view}`">
    <template #description>
      <p>{{ t(`sales.quote.states.${key}.body`) }}</p>
      <p v-if="props.quote.signed_by" data-testid="quote-signed-by">{{ t('sales.quote.signedBy', { name: props.quote.signed_by }) }}</p>
      <p v-if="answeredOn" data-testid="quote-answered-at">{{ t('sales.quote.answeredOn', { date: answeredOn }) }}</p>
      <p v-if="needsPayment" class="mt-2 font-semibold text-highlighted" data-testid="quote-payment-next-step">{{ t('sales.quote.paymentNextStep') }}</p>
    </template>
    <template v-if="needsPayment" #actions>
      <UButton
        type="button"
        size="sm"
        icon="i-lucide-arrow-down"
        class="liwan-print-hide"
        :disabled="!hydrated"
        :label="t('sales.quote.goToPayment')"
        data-testid="quote-go-to-payment"
        @click="emit('goToPayment')"
      />
    </template>
  </UAlert>
</template>
