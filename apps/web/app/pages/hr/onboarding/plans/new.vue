<script setup lang="ts">
import PlanForm from '@/components/hr/lifecycle/PlanForm.vue'
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import type SharedActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'

type PlanStep = 'details' | 'steps'

const NAMESPACE = 'hrOnboarding'
const { t } = useI18n()
const { can } = useAccess()
const backTo = '/hr/onboarding/plans'
const canManage = computed(() => can('hr.onboarding.manage'))
const step = ref<PlanStep>('details')
const modalRef = ref<InstanceType<typeof SharedActionModal> | null>(null)
const formRef = ref<InstanceType<typeof PlanForm> | null>(null)

const modalStep = computed<string>({
  get: () => step.value,
  set: (next) => {
    if (next === 'details' || next === 'steps') step.value = next
  },
})

const steps = computed<ActionStep[]>(() => [
  {
    id: 'details',
    title: t('hr.lifecycle.stepDetails'),
    icon: 'i-lucide-file-text',
    validate: () => formRef.value?.validateStep('details') ?? true,
  },
  {
    id: 'steps',
    title: t('hrOnboarding.form.steps'),
    icon: 'i-lucide-list-checks',
    validate: () => formRef.value?.validateStep('steps') ?? true,
  },
])

function onErrorStep(target: PlanStep) {
  modalRef.value?.clearError()
  modalRef.value?.jumpToStep(target, { markAsError: true })
}

function saved() {
  void navigateTo({ path: backTo }, { replace: true })
}
</script>

<template>
  <SharedActionModal
    ref="modalRef"
    v-model:step="modalStep"
    :title="t('hrOnboarding.plans.new')"
    :back-to="backTo"
    :steps="canManage ? steps : undefined"
    :pending="formRef?.isPending"
  >
    <SharedForbiddenState v-if="!canManage" :description="t('hrOnboarding.errors.forbidden')" />
    <PlanForm
      v-else
      ref="formRef"
      area="onboarding"
      :namespace="NAMESPACE"
      :back-to="backTo"
      :active-step="step"
      @next="modalRef?.next()"
      @prev="modalRef?.prev()"
      @error-step="onErrorStep"
      @saved="saved"
    />
  </SharedActionModal>
</template>
