<script setup lang="ts">
import type { PayDocumentKind } from '@liwan/contracts'
import { formatPayAmount, formatPayDateTime, payDeadline, paymentMethodPresentation, paymentOrderRemainingMinutes, payViewerTimeZone, type PayableDocument } from '@/composables/paymentPay'

// What the payer sees of an invoice or an online order: the amount due (or amount paid once settled), who it is owed to
// with VAT/CR registration and contact details, its number and deadline (an invoice's due date, the moment an unpaid
// order expires with its time zone and remaining minutes when close), and the printable payment receipt once paid.
const props = defineProps<{ kind: PayDocumentKind; payable: PayableDocument }>()
const { t, locale } = useI18n()
// Format moments in Asia/Riyadh during SSR and initial hydration so there is never a "—" flash or hydration mismatch,
// then switch to the viewer's browser time zone once mounted.
const hydrated = useHydrated()
const timeZone = computed(() => (hydrated.value ? payViewerTimeZone() : 'Asia/Riyadh'))
const deadline = computed(() => payDeadline(props.payable, locale.value, props.kind === 'order' ? timeZone.value : undefined))
const paid = computed(() => props.payable.status === 'paid')
const heroAmount = computed(() => (paid.value ? props.payable.amount_paid : props.payable.amount_due))
// The server says whether tax shows on this document: its company is registered for VAT, or the document already
// carries tax. A registered zero-rated document shows its tax lines at zero. The total is shown whenever it differs
// from the hero amount (a part payment or a deposit), taxed or not.
const taxed = computed(() => props.payable.tax_applies)
const hasContact = computed(() => Boolean(props.payable.company_contact.phone || props.payable.company_contact.email))

const nowMs = ref(0)
let timer: ReturnType<typeof setInterval> | undefined
onMounted(() => {
  nowMs.value = Date.now()
  if (props.kind === 'order' && props.payable.status === 'payable') {
    timer = setInterval(() => { nowMs.value = Date.now() }, 30_000)
  }
})
onBeforeUnmount(() => clearInterval(timer))

const remainingMinutes = computed(() => {
  if (!hydrated.value || !nowMs.value || props.kind !== 'order' || props.payable.status !== 'payable') return null
  if (!('expires_at' in props.payable)) return null
  return paymentOrderRemainingMinutes(props.payable.expires_at, nowMs.value)
})

const receiptMethod = computed(() => {
  const receipt = props.payable.receipt
  if (!receipt) return null
  const lookup = receipt.method ?? receipt.method_name
  if (!lookup) return null
  const presentation = paymentMethodPresentation(lookup)
  return presentation.labelKey ? t(presentation.labelKey) : (receipt.method_name ?? receipt.method)
})
const receiptAmountLabel = computed(() => (
  props.payable.receipt && props.payable.receipt.amount !== props.payable.amount_paid
    ? t('payments.receipt.lastAmount')
    : t('payments.receipt.amount')
))

function printReceipt() {
  if (typeof window !== 'undefined') window.print()
}
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)">
    <SharedSubCard v-if="payable.status !== 'not_payable'" tone="tinted" class="grid gap-1 text-center">
      <span class="text-sm text-muted" data-testid="pay-amount-label">{{ t(paid ? 'payments.pay.amountPaid' : 'payments.pay.amountDue') }}</span>
      <bdi dir="ltr" class="font-display text-2xl font-bold text-highlighted tabular-nums" data-testid="pay-amount-due">{{ formatPayAmount(heroAmount, payable.currency) }} <span class="text-base font-normal text-muted">{{ payable.currency }}</span></bdi>
    </SharedSubCard>
    <dl class="divide-y divide-default">
      <SharedPropertyRow :label="t('payments.pay.merchant')" :value="payable.merchant" data-testid="pay-merchant" />
      <SharedPropertyRow v-if="payable.company_vat" :label="t('payments.pay.vatNumber')" data-testid="pay-company-vat">
        <bdi dir="ltr" class="tabular-nums">{{ payable.company_vat }}</bdi>
      </SharedPropertyRow>
      <SharedPropertyRow v-if="payable.company_registry" :label="t('payments.pay.registryNumber')" data-testid="pay-company-registry">
        <bdi dir="ltr" class="tabular-nums">{{ payable.company_registry }}</bdi>
      </SharedPropertyRow>
      <SharedPropertyRow :label="t(`payments.pay.${kind}.number`)" data-testid="pay-number"><bdi dir="ltr" class="tabular-nums">{{ payable.number }}</bdi></SharedPropertyRow>
      <SharedPropertyRow v-if="kind === 'order' && deadline" :label="t('payments.pay.order.deadline')" data-testid="pay-expires-at">
        <span class="grid justify-items-end gap-0.5 text-end">
          <span>{{ deadline }}</span>
          <span class="text-xs text-muted">{{ t('payments.pay.order.timezoneNote', { tz: timeZone }) }}</span>
          <span v-if="remainingMinutes !== null" class="text-xs font-medium text-warning" data-testid="pay-order-remaining">
            {{ remainingMinutes === 0 ? t('payments.pay.order.lessThanMinute') : t('payments.pay.order.remainingMinutes', { count: remainingMinutes }, remainingMinutes) }}
          </span>
        </span>
      </SharedPropertyRow>
      <SharedPropertyRow v-else :label="t(`payments.pay.${kind}.deadline`)" :value="deadline" :data-testid="kind === 'order' ? 'pay-expires-at' : 'pay-due-date'" />
      <SharedPropertyRow v-if="taxed" :label="t('payments.pay.untaxed')" data-testid="pay-untaxed">
        <bdi dir="ltr" class="tabular-nums">{{ formatPayAmount(payable.amount_untaxed, payable.currency) }} {{ payable.currency }}</bdi>
      </SharedPropertyRow>
      <SharedPropertyRow v-if="taxed" :label="t('payments.pay.tax')" data-testid="pay-tax">
        <bdi dir="ltr" class="tabular-nums">{{ formatPayAmount(payable.amount_tax, payable.currency) }} {{ payable.currency }}</bdi>
      </SharedPropertyRow>
      <SharedPropertyRow v-if="payable.amount_total !== heroAmount" :label="t(`payments.pay.${kind}.total`)" data-testid="pay-total">
        <bdi dir="ltr" class="tabular-nums">{{ formatPayAmount(payable.amount_total, payable.currency) }} {{ payable.currency }}</bdi>
      </SharedPropertyRow>
    </dl>
    <SharedSubCard v-if="paid && payable.receipt" tone="tinted" class="grid gap-2" data-testid="pay-receipt">
      <p class="text-sm font-semibold text-highlighted">{{ t('payments.receipt.title') }}</p>
      <dl class="divide-y divide-default">
        <SharedPropertyRow :label="t('payments.receipt.reference')" data-testid="pay-receipt-reference">
          <bdi dir="ltr" class="tabular-nums">{{ payable.receipt.reference }}</bdi>
        </SharedPropertyRow>
        <SharedPropertyRow v-if="payable.receipt.paid_at" :label="t('payments.receipt.paidAt')" data-testid="pay-receipt-paid-at">
          <bdi dir="ltr" class="tabular-nums">{{ formatPayDateTime(payable.receipt.paid_at, locale, timeZone) }}</bdi>
        </SharedPropertyRow>
        <SharedPropertyRow v-if="receiptMethod" :label="t('payments.receipt.method')" :value="receiptMethod" data-testid="pay-receipt-method" />
        <SharedPropertyRow :label="receiptAmountLabel" data-testid="pay-receipt-amount">
          <bdi dir="ltr" class="tabular-nums">{{ formatPayAmount(payable.receipt.amount, payable.currency) }} {{ payable.currency }}</bdi>
        </SharedPropertyRow>
      </dl>
    </SharedSubCard>
    <UButton
      v-if="paid"
      type="button"
      color="neutral"
      variant="outline"
      icon="i-lucide-printer"
      class="liwan-print-hide w-full justify-center"
      :disabled="!hydrated"
      :label="t('payments.receipt.print')"
      data-testid="pay-print-receipt"
      @click="printReceipt"
    />
    <SharedSubCard v-if="hasContact" tone="tinted" class="grid gap-2 text-sm" data-testid="pay-company-contact">
      <p class="font-medium text-highlighted">{{ t('payments.pay.contactTitle') }}</p>
      <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
        <a v-if="payable.company_contact.phone" :href="`tel:${payable.company_contact.phone}`" class="inline-flex items-center gap-1.5 text-primary hover:underline" data-testid="pay-company-phone">
          <UIcon name="i-lucide-phone" class="size-4 shrink-0" aria-hidden="true" />
          <bdi dir="ltr" class="tabular-nums">{{ payable.company_contact.phone }}</bdi>
        </a>
        <a v-if="payable.company_contact.email" :href="`mailto:${payable.company_contact.email}`" class="inline-flex items-center gap-1.5 text-primary hover:underline" data-testid="pay-company-email">
          <UIcon name="i-lucide-mail" class="size-4 shrink-0" aria-hidden="true" />
          <bdi dir="ltr">{{ payable.company_contact.email }}</bdi>
        </a>
      </div>
    </SharedSubCard>
  </div>
</template>
