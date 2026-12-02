<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import RunCancel from '@/components/hr/lifecycle/RunCancel.vue'
import RunSteps from '@/components/hr/lifecycle/RunSteps.vue'
import { useCancelHrOnboardingRun, useCompleteHrOnboardingStep, useHrOnboardingRun } from '@/composables/useHrOnboarding'
import { ApiError } from '@/composables/useApi'

const NAMESPACE = 'hrOnboarding'
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const runId = computed(() => Number(route.params.runId))
const validId = computed(() => Number.isSafeInteger(runId.value) && runId.value > 0)
const query = useHrOnboardingRun(computed(() => validId.value ? runId.value : null))
const run = computed(() => query.data.value)
const pageError = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t(`${NAMESPACE}.errors.notFound`))))
const backTo = computed(() => safeReturnTo(route.query.returnTo, '/hr/onboarding', ['/hr']))
const stepError = ref<unknown>(null)
const { mutateAsync: completeStep, isPending } = useCompleteHrOnboardingStep()
async function complete(stepId: number, feedback?: string) {
  if (!run.value || isPending.value) return
  try {
    await completeStep({ runId: run.value.id, stepId, feedback })
    stepError.value = null
  } catch (error) {
    stepError.value = error
  }
}
const { mutateAsync: cancelRun, isPending: cancelling } = useCancelHrOnboardingRun()
async function cancel(reason: string) {
  if (!run.value || cancelling.value) return
  try {
    await cancelRun({ runId: run.value.id, reason })
    stepError.value = null
  } catch (error) {
    stepError.value = error
  }
}
const STATE_TONES = { open: 'info', done: 'success', cancelled: 'neutral' } as const
</script>

<template>
  <SharedRecordPage
    :keep-content="!!run"
    :title="run ? t(`${NAMESPACE}.runs.title`) : t(`${NAMESPACE}.title`)"
    :back-to="backTo"
    :loading="query.isLoading.value"
    :error="pageError"
    @retry="query.refetch"
  >
    <SharedIdentityCard v-if="run" :id="run.id" :name="run.employee.name" :subtitle="run.plan.name">
      <template #badge>
        <SharedStatusBadge size="sm" :tone="STATE_TONES[run.state]" :label="t(`${NAMESPACE}.states.${run.state}`)" />
      </template>
    </SharedIdentityCard>
    <UAlert v-if="stepError" role="alert" color="error" variant="subtle" :title="t(`${NAMESPACE}.form.saveError`)" />
    <RunCancel v-if="run" :run="run" :namespace="NAMESPACE" :pending="cancelling" @confirm="cancel" />
    <SharedRecordSection v-if="run" :title="t(`${NAMESPACE}.run.steps`)">
      <RunSteps :run="run" :namespace="NAMESPACE" :pending="isPending" @complete="complete" />
    </SharedRecordSection>
    <template v-if="run" #aside>
      <SharedPropertiesPanel>
        <SharedPropertyRow :label="t(`${NAMESPACE}.runs.planDate`)"><bdi dir="ltr">{{ formatDate(run.plan_date) }}</bdi></SharedPropertyRow>
        <SharedPropertyRow :label="t(`${NAMESPACE}.run.launchedBy`)" :value="run.launched_by.name" />
        <SharedPropertyRow :label="t(`${NAMESPACE}.runs.progress`)" :value="`${run.done} / ${run.total}`" />
      </SharedPropertiesPanel>
    </template>
  </SharedRecordPage>
</template>
