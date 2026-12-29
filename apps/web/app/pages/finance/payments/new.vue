<script setup lang="ts">
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import type SharedActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import PaymentForm from '@/components/finance/payments/PaymentForm.vue'
import StandalonePaymentForm from '@/components/finance/payments/StandalonePaymentForm.vue'
import PaymentList from '@/components/finance/payments/PaymentList.vue'
import { usePaymentCreatePage } from '@/components/finance/payments/usePaymentCreatePage'

type StandalonePaymentStep = 'party' | 'payment'

const { t } = useI18n()
const page = usePaymentCreatePage()
const step = ref<StandalonePaymentStep>('party')
const modalRef = ref<InstanceType<typeof SharedActionModal> | null>(null)
const standaloneFormRef = ref<InstanceType<typeof StandalonePaymentForm> | null>(null)
const paymentFormRef = ref<InstanceType<typeof PaymentForm> | null>(null)

const modalStep = computed<string>({
  get: () => step.value,
  set: (next) => {
    if (next === 'party' || next === 'payment') step.value = next
  },
})

const standaloneSteps = computed<ActionStep[]>(() => [
  {
    id: 'party',
    title: t('financeDocuments.payments.standalone.party'),
    icon: 'i-lucide-user-round',
    validate: () => standaloneFormRef.value?.validateStep('party') ?? true,
  },
  {
    id: 'payment',
    title: t('financeDocuments.payments.form.payment'),
    icon: 'i-lucide-banknote',
    validate: () => standaloneFormRef.value?.validateStep('payment') ?? true,
  },
])

function onErrorStep(target: StandalonePaymentStep) {
  modalRef.value?.clearError()
  modalRef.value?.jumpToStep(target, { markAsError: true })
}
</script>

<template>
  <SharedListPage v-bind="page.list"><PaymentList background /></SharedListPage>
  <SharedActionModal
    ref="modalRef"
    v-model:step="modalStep"
    :title="page.title"
    :back-to="page.backTo"
    :steps="page.allowed && page.standalone ? standaloneSteps : undefined"
    :pending="page.standalone ? standaloneFormRef?.isPending : paymentFormRef?.isPending"
  >
    <StandalonePaymentForm
      v-if="page.allowed && page.standalone"
      ref="standaloneFormRef"
      :back-to="page.backTo"
      :active-step="step"
      @next="modalRef?.next()"
      @prev="modalRef?.prev()"
      @error-step="onErrorStep"
      @saved="page.saved"
    />
    <PaymentForm
      v-else-if="page.allowed"
      ref="paymentFormRef"
      :invoice-ids="page.invoiceIds"
      :back-to="page.backTo"
      @saved="page.saved"
    />
    <SharedForbiddenState v-else :description="t('financeDocuments.forbidden')" />
  </SharedActionModal>
</template>
