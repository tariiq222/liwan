<script setup lang="ts">
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import type SharedActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import PlanForm from '@/components/hr/insurance/PlanForm.vue'
import { owningListBack } from '@/utils/recordListOrigin'
import type { HrInsurancePlan } from '@liwan/contracts'

type PlanStep = 'plan' | 'validity'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()

const sourcePaths = useRecordListPaths(['/hr/insurance'])
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))
const providers = useHrInsuranceProviders('true')
const ready = computed(() => !providers.isLoading.value && !providers.error.value)
const step = ref<PlanStep>('plan')
const modalRef = ref<InstanceType<typeof SharedActionModal> | null>(null)
const formRef = ref<InstanceType<typeof PlanForm> | null>(null)

const modalStep = computed<string>({
  get: () => step.value,
  set: (next) => {
    if (next === 'plan' || next === 'validity') step.value = next
  },
})

const steps = computed<ActionStep[]>(() => [
  {
    id: 'plan',
    title: t('hrInsurance.form.planDetails'),
    icon: 'i-lucide-shield',
    validate: () => formRef.value?.validateStep('plan') ?? true,
  },
  {
    id: 'validity',
    title: t('hr.insurance.stepValidity'),
    icon: 'i-lucide-calendar-range',
    validate: () => formRef.value?.validateStep('validity') ?? true,
  },
])

function onErrorStep(target: PlanStep) {
  modalRef.value?.clearError()
  modalRef.value?.jumpToStep(target, { markAsError: true })
}

function saved(plan: HrInsurancePlan) {
  void navigateTo({
    path: `/hr/insurance/plans/${plan.id}`,
    query: { returnTo: router.resolve(backTo.value).fullPath },
  }, { replace: true })
}
</script>

<template>
  <SharedActionModal
    ref="modalRef"
    v-model:step="modalStep"
    :title="t('hrInsurance.newPlan')"
    :back-to="backTo"
    :steps="ready ? steps : undefined"
    :pending="formRef?.isPending"
  >
    <SharedPageState :loading="providers.isLoading.value" :error="providers.error.value" @retry="providers.refetch">
      <PlanForm
        ref="formRef"
        :providers="providers.data.value?.items ?? []"
        :back-to="backTo"
        :active-step="step"
        @next="modalRef?.next()"
        @prev="modalRef?.prev()"
        @error-step="onErrorStep"
        @saved="saved"
      />
    </SharedPageState>
  </SharedActionModal>
</template>
