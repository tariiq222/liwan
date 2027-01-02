<script setup lang="ts">
import { PaymentRefundCreateSchema, type PaymentOrderDetail } from '@liwan/contracts'
import { focusFormField } from '@liwan/ui/app/utils/formErrors'
import { canOfferPaymentRefund, paymentRefundAmount, paymentRefundFailure, type PaymentRefundFailure } from '@/composables/paymentOrders'
import { useRecordPaymentRefund } from '@/composables/usePaymentOrders'
import { hasCapability, mayDecide } from '@/utils/accessPolicy'
import { currencyLabel, formatCurrency } from '@/utils/formatCurrency'

// The refund block of an online order: it writes down money the tenant already gave back in its gateway's dashboard, and
// moves none. The block shows only while money is due back; the message of a failure outlives it, because the order read
// again after that failure may have nothing due any more. What the person typed is kept apart from the order, so a read
// in the background never changes it.
const props = defineProps<{ order: PaymentOrderDetail }>()
const { t, locale } = useI18n()
const { me } = useMe()
const toast = useToast()
const hydrated = useHydrated()
const { mutateAsync: record, isPending } = useRecordPaymentRefund()

const offered = computed(() => canOfferPaymentRefund(me.value, props.order))
const unavailableKey = computed(() => `payments.onlineOrders.refund.unavailable.${mayDecide(me.value) && !hasCapability(me.value, 'payments.refund') ? 'noPermission' : 'readOnly'}`)

const form = ref<HTMLFormElement | null>(null)
/** What was typed over the amount due; null until then, so an untouched field follows the order. */
const typedAmount = ref<string | null>(null)
const amountInput = computed({ get: () => typedAmount.value ?? String(props.order.amount_to_refund), set: (text) => { typedAmount.value = text } })
const reference = ref('')
const submitted = ref(false)
const failure = ref<PaymentRefundFailure | null>(null)
const dirty = computed(() => isPending.value || typedAmount.value !== null || reference.value !== '')

const amount = computed(() => paymentRefundAmount(props.order, amountInput.value))
const referenceValid = computed(() => PaymentRefundCreateSchema.shape.reference.safeParse(reference.value).success)
const amountError = computed(() => {
  if (!submitted.value) return undefined
  if (!amount.value.ok) return t(amount.value.key)
  return failure.value?.field === 'amount' ? t(failure.value.key) : undefined
})
const referenceError = computed(() => submitted.value && (!referenceValid.value || failure.value?.field === 'reference')
  ? t('payments.onlineOrders.refund.errors.reference')
  : undefined)
/** The field of the failure is on screen and shows it. The order read again may take the field, or the whole form, away. */
const shownAtField = computed(() => offered.value
  && (failure.value?.field === 'reference' || (failure.value?.field === 'amount' && props.order.partial_refunds)))
const notice = computed(() => {
  if (!failure.value || shownAtField.value) return null
  return { title: t(failure.value.key), color: failure.value.outcome === 'uncertain' ? 'warning' as const : 'error' as const }
})

async function focusFirstError() {
  await nextTick()
  const field = amountError.value ? 'amount' : referenceError.value ? 'reference' : null
  if (field && form.value) focusFormField(form.value, field)
}

async function save() {
  if (!hydrated.value || isPending.value) return
  submitted.value = true
  failure.value = null
  const checked = amount.value
  if (!checked.ok || !referenceValid.value) return focusFirstError()
  try {
    await record({ id: props.order.id, refund: { amount: checked.amount, reference: reference.value } })
  } catch (error) {
    failure.value = paymentRefundFailure(error)
    return focusFirstError()
  }
  typedAmount.value = null
  reference.value = ''
  submitted.value = false
  toast.add({ title: t('payments.onlineOrders.refund.done'), color: 'success' })
}
</script>

<template>
  <UAlert v-if="notice" role="alert" variant="subtle" icon="i-lucide-triangle-alert" :color="notice.color" :title="notice.title" data-testid="payment-order-refund-error" />
  <SharedRecordSection
    v-if="props.order.amount_to_refund > 0"
    :variant="offered ? 'action' : 'tinted'"
    :title="t('payments.onlineOrders.refund.title')"
    :description="offered ? t('payments.onlineOrders.refund.hint') : undefined"
    data-testid="payment-order-refund"
  >
    <form v-if="offered" ref="form" class="grid gap-4" novalidate data-testid="payment-order-refund-form" @submit.prevent="save">
      <SharedUnsavedChanges :dirty="dirty" />
      <p v-if="!props.order.partial_refunds" class="text-sm text-highlighted" data-testid="payment-order-refund-fixed-amount">
        {{ t('payments.onlineOrders.refund.fixedAmount', { amount: formatCurrency(props.order.amount_to_refund, props.order.currency, locale) }) }}
      </p>
      <div class="liwan-auto-grid">
        <SharedMoneyField
          v-if="props.order.partial_refunds"
          v-model="amountInput"
          name="amount"
          required
          submitted
          :label="t('payments.onlineOrders.refund.amount')"
          :unit="currencyLabel(props.order.currency, locale)"
          :error="amountError"
          :disabled="!hydrated || isPending"
          data-testid="payment-order-refund-amount"
        />
        <SharedFormField name="reference" required submitted :label="t('payments.onlineOrders.refund.reference')" :help="t('payments.onlineOrders.refund.referenceHint')" :error="referenceError">
          <UInput v-model="reference" dir="ltr" class="w-full" autocomplete="off" :disabled="!hydrated || isPending" data-testid="payment-order-refund-reference" />
        </SharedFormField>
      </div>
      <div>
        <UButton type="submit" :label="t('payments.onlineOrders.refund.submit')" :loading="isPending" :disabled="!hydrated || isPending" data-testid="payment-order-refund-submit" />
      </div>
    </form>
    <p v-else class="text-sm text-muted" data-testid="payment-order-refund-unavailable">{{ t(unavailableKey) }}</p>
  </SharedRecordSection>
</template>
