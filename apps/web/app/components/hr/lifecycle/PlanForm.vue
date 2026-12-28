<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import type { HrActivityPlan, HrPlanStepInput } from '@liwan/contracts'
import { saveErrorMessage } from '@/utils/formFeedback'
import { ApiError } from '@/composables/useApi'
import { useHrDepartments } from '@/composables/useHrDepartments'
import PersonPicker from '@/components/shared/form/PersonPicker.vue'
import {
  useCreateHrActivityPlan,
  usePatchHrActivityPlan,
  type HrLifecycleArea,
} from '@/composables/useHrOnboarding'

// The create/edit surface of one lifecycle plan: the plan fields plus its steps, which
// replace the plan's templates on save.
type PlanStep = 'details' | 'steps'

const props = defineProps<{
  area: HrLifecycleArea
  namespace: string
  plan?: HrActivityPlan | null
  backTo: RouteLocationRaw
  activeStep?: PlanStep
}>()
const emit = defineEmits<{
  saved: [plan: HrActivityPlan]
  next: []
  prev: []
  'error-step': [step: PlanStep]
}>()
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const isStepped = computed(() => props.activeStep !== undefined)
const formError = ref<unknown>(null)
const errorMessage = computed(() => formError.value
  ? saveErrorMessage(formError.value, t(`${props.namespace}.form.saveError`), t('errors.saveUncertain'))
  : undefined)
const nameError = ref<string>()
const stepsError = ref<string>()
const canManage = computed(() => can(`hr.${props.area}.manage`))
const departments = useHrDepartments()
const departmentOptions = computed(() => [
  { value: 'none', label: t(`${props.namespace}.form.anyDepartment`) },
  ...(departments.data.value?.items ?? []).map(department => ({ value: String(department.id), label: department.name })),
])
const responsibleOptions = computed(() => [
  { value: 'manager', label: t(`${props.namespace}.form.typeManager`) },
  { value: 'coach', label: t(`${props.namespace}.form.typeCoach`) },
  { value: 'employee', label: t(`${props.namespace}.form.typeEmployee`) },
  { value: 'other', label: t(`${props.namespace}.form.typeOther`) },
])
const unitOptions = computed(() => [
  { value: 'days', label: t(`${props.namespace}.form.delayDays`) },
  { value: 'weeks', label: t(`${props.namespace}.form.delayWeeks`) },
  { value: 'months', label: t(`${props.namespace}.form.delayMonths`) },
])
const delayFromOptions = computed(() => [
  { value: 'before_plan_date', label: t(`${props.namespace}.form.beforePlanDate`) },
  { value: 'after_plan_date', label: t(`${props.namespace}.form.afterPlanDate`) },
])
const name = ref('')
const departmentId = ref<number | null>(null)
const active = ref(true)
const steps = ref<HrPlanStepInput[]>([])
const savedState = ref('')
const { mutateAsync: create, isPending: creating } = useCreateHrActivityPlan(props.area)
const { mutateAsync: update, isPending: updating } = usePatchHrActivityPlan(props.area)
const pending = computed(() => creating.value || updating.value)
const off = computed(() => !canManage.value || !hydrated.value || pending.value)

watch(name, () => { nameError.value = undefined })
watch(() => steps.value.length, (count) => { if (count > 0) stepsError.value = undefined })

function inputFrom(plan: HrActivityPlan): HrPlanStepInput[] {
  return plan.steps.map(step => ({
    summary: step.summary,
    responsible_type: step.responsible_type,
    responsible_user_id: step.responsible?.id ?? null,
    delay_count: step.delay_count,
    delay_unit: step.delay_unit,
    delay_from: step.delay_from,
  }))
}
function emptyStep(): HrPlanStepInput {
  return {
    summary: '', responsible_type: 'manager', responsible_user_id: null,
    delay_count: 0, delay_unit: 'days', delay_from: 'before_plan_date',
  }
}
function state() {
  return JSON.stringify([name.value, departmentId.value, active.value, steps.value])
}
const dirty = computed(() => savedState.value !== state())

watch(() => props.plan, (plan) => {
  name.value = plan?.name ?? ''
  departmentId.value = plan?.department?.id ?? null
  active.value = plan?.active ?? true
  steps.value = plan ? inputFrom(plan) : [emptyStep()]
  savedState.value = state()
}, { immediate: true })

const DETAILS_SERVER_FIELDS = new Set(['name', 'department_id', 'active'])
const STEP_LEAF_SERVER_FIELDS = new Set(['summary', 'responsible_type', 'responsible_user_id', 'delay_count', 'delay_unit', 'delay_from'])
function stepForServerField(field: string | undefined): PlanStep | null {
  if (!field) return null
  if (DETAILS_SERVER_FIELDS.has(field)) return 'details'
  if (field === 'steps' || field.startsWith('steps.') || field.startsWith('steps[') || STEP_LEAF_SERVER_FIELDS.has(field)) return 'steps'
  return null
}

function fieldError(field: string) {
  if (field === 'name' && nameError.value) return nameError.value
  if (field === 'steps' && stepsError.value) return stepsError.value
  return formError.value instanceof ApiError && formError.value.field === field ? formError.value.message : undefined
}
function setStepUser(step: HrPlanStepInput, value: unknown) {
  step.responsible_user_id = typeof value === 'number' && value > 0 ? value : null
}
function addStep() { steps.value = [...steps.value, emptyStep()] }
function removeStep(index: number) { steps.value = steps.value.filter((_, position) => position !== index) }

function validateStep(target: PlanStep): boolean {
  if (target === 'details') {
    nameError.value = undefined
    if (!name.value.trim()) {
      nameError.value = t(`${props.namespace}.form.name`)
      void nextTick(() => {
        if (typeof document !== 'undefined') document.getElementById('hr-lifecycle-plan-name')?.focus()
      })
      return false
    }
    return true
  }
  stepsError.value = undefined
  if (!steps.value.length) {
    stepsError.value = t(`${props.namespace}.form.stepsRequired`)
    return false
  }
  return true
}

let submitting = false
async function submit() {
  if (off.value || submitting) return
  if (isStepped.value) {
    if (!validateStep('details')) {
      emit('error-step', 'details')
      return
    }
    if (!validateStep('steps')) return
  } else {
    if (!validateStep('details')) return
    if (!validateStep('steps')) return
  }
  submitting = true
  const payload = {
    name: name.value.trim(),
    department_id: departmentId.value,
    steps: steps.value.map(step => ({ ...step, responsible_user_id: step.responsible_type === 'other' ? step.responsible_user_id : null })),
  }
  try {
    const plan = props.plan
      ? await update({ id: props.plan.id, patch: { ...payload, active: active.value } })
      : await create(payload)
    savedState.value = state()
    formError.value = null
    emit('saved', plan)
  } catch (error) {
    formError.value = error
    if (isStepped.value && error instanceof ApiError) {
      const targetStep = stepForServerField(error.field)
      if (targetStep) emit('error-step', targetStep)
    }
  } finally { submitting = false }
}

function onFormSubmit() {
  if (off.value || submitting) return
  if (isStepped.value && props.activeStep !== 'steps') {
    emit('next')
    return
  }
  return submit()
}

defineExpose({ validateStep, submit, isPending: pending })
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="{ name, departmentId, active, steps }" class="liwan-form" method="post" :loading-auto="false" novalidate data-testid="hr-lifecycle-plan-form" @submit="onFormSubmit">
    <UAlert v-if="formError" role="alert" color="error" variant="subtle" :title="t(`${namespace}.form.saveError`)" :description="errorMessage" data-testid="hr-lifecycle-plan-error" />
    <div v-show="!isStepped || props.activeStep === 'details'" data-testid="hr-lifecycle-plan-step-details">
      <SharedFormSection panel :title="t(`${namespace}.plans.title`)">
        <div class="liwan-auto-grid">
          <UFormField :label="t(`${namespace}.form.name`)" name="hr-lifecycle-plan-name" required :error="fieldError('name')">
            <UInput id="hr-lifecycle-plan-name" v-model="name" class="w-full" :placeholder="t(`${namespace}.form.namePlaceholder`)" :disabled="off" required />
          </UFormField>
          <UFormField :label="t(`${namespace}.form.department`)" name="hr-lifecycle-plan-department" :error="fieldError('department_id')">
            <USelect
              id="hr-lifecycle-plan-department"
              class="w-full"
              :model-value="departmentId ? String(departmentId) : 'none'"
              :items="departmentOptions"
              :disabled="off"
              @update:model-value="departmentId = !$event || $event === 'none' ? null : Number($event)"
            />
          </UFormField>
          <UFormField v-if="plan" :label="t(`${namespace}.form.active`)" name="hr-lifecycle-plan-active">
            <UCheckbox v-model="active" :disabled="off" :label="t(`${namespace}.form.active`)" />
          </UFormField>
        </div>
      </SharedFormSection>
    </div>
    <div v-show="!isStepped || props.activeStep === 'steps'" data-testid="hr-lifecycle-plan-step-steps">
      <SharedFormSection panel :title="t(`${namespace}.form.steps`)">
        <div class="grid gap-4">
          <UAlert v-if="stepsError" role="alert" color="error" variant="subtle" :title="stepsError" />
          <div v-for="(step, index) in steps" :key="index" class="grid gap-3 border-default border-t pt-4 first:border-t-0 first:pt-0">
            <div class="liwan-auto-grid">
              <UFormField :label="t(`${namespace}.form.stepSummary`)" :name="`step-${index}-summary`" required>
                <UInput v-model="step.summary" class="w-full" :disabled="off" required />
              </UFormField>
              <UFormField :label="t(`${namespace}.form.responsibleType`)" :name="`step-${index}-responsible`">
                <USelect
                  class="w-full"
                  :model-value="step.responsible_type"
                  :items="responsibleOptions"
                  :disabled="off"
                  @update:model-value="step.responsible_type = String($event) as HrPlanStepInput['responsible_type']"
                />
              </UFormField>
              <UFormField v-if="step.responsible_type === 'other'" :label="t(`${namespace}.form.responsibleUser`)" :name="`step-${index}-user`" required>
                <PersonPicker
                  :model-value="step.responsible_user_id ?? null"
                  value-key="id"
                  :placeholder="t(`${namespace}.form.responsibleUser`)"
                  @update:model-value="setStepUser(step, $event)"
                />
              </UFormField>
              <UFormField :label="t(`${namespace}.form.delayCount`)" :name="`step-${index}-delay`">
                <UInput v-model.number="step.delay_count" type="number" dir="ltr" inputmode="numeric" min="0" class="w-full" :disabled="off" />
              </UFormField>
              <UFormField :label="t(`${namespace}.form.delayUnit`)" :name="`step-${index}-unit`">
                <USelect
                  class="w-full"
                  :model-value="step.delay_unit"
                  :items="unitOptions"
                  :disabled="off"
                  @update:model-value="step.delay_unit = String($event) as HrPlanStepInput['delay_unit']"
                />
              </UFormField>
              <UFormField :label="t(`${namespace}.form.delayFrom`)" :name="`step-${index}-from`">
                <USelect
                  class="w-full"
                  :model-value="step.delay_from"
                  :items="delayFromOptions"
                  :disabled="off"
                  @update:model-value="step.delay_from = String($event) as HrPlanStepInput['delay_from']"
                />
              </UFormField>
            </div>
            <div class="flex justify-end">
              <UButton
                type="button"
                color="neutral"
                variant="ghost"
                size="sm"
                icon="i-lucide-trash-2"
                :disabled="off || steps.length === 1"
                :label="t(`${namespace}.form.removeStep`)"
                @click="removeStep(index)"
              />
            </div>
          </div>
          <div>
            <UButton type="button" color="neutral" variant="outline" size="sm" icon="i-lucide-plus" :disabled="off" :label="t(`${namespace}.form.addStep`)" @click="addStep" />
          </div>
        </div>
      </SharedFormSection>
    </div>
    <SharedFormActions v-if="isStepped">
      <div class="flex flex-wrap items-center gap-2">
        <UButton
          v-if="props.activeStep === 'details'"
          type="button"
          color="neutral"
          variant="outline"
          :to="props.backTo"
          :disabled="off"
          :label="t('app.cancel')"
          data-testid="hr-lifecycle-plan-cancel"
        />
        <template v-else>
          <UButton
            type="button"
            color="neutral"
            variant="outline"
            icon="i-lucide-arrow-left"
            :ui="{ leadingIcon: 'rtl:rotate-180' }"
            :disabled="off"
            :label="t('states.previous')"
            data-testid="hr-lifecycle-plan-prev"
            @click="emit('prev')"
          />
          <UButton
            type="button"
            color="neutral"
            variant="ghost"
            :to="props.backTo"
            :disabled="off"
            :label="t('app.cancel')"
            data-testid="hr-lifecycle-plan-cancel"
          />
        </template>
      </div>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton
          v-if="props.activeStep !== 'steps'"
          type="submit"
          color="primary"
          trailing-icon="i-lucide-arrow-right"
          :ui="{ trailingIcon: 'rtl:rotate-180' }"
          :disabled="off"
          :label="t('states.next')"
          data-testid="hr-lifecycle-plan-next"
        />
        <UButton
          v-else
          type="submit"
          color="primary"
          icon="i-lucide-check"
          :disabled="off"
          :loading="pending"
          :label="t(props.plan ? 'app.saveChanges' : 'app.create')"
          data-testid="hr-lifecycle-plan-submit"
        />
      </div>
    </SharedFormActions>
    <SharedFormActions v-else>
      <UButton type="button" color="neutral" variant="outline" :to="props.backTo" :label="t('app.cancel')" />
      <UButton type="submit" color="primary" :disabled="off" :loading="pending" :label="t(props.plan ? 'app.saveChanges' : 'app.create')" data-testid="hr-lifecycle-plan-submit" />
    </SharedFormActions>
  </UForm>
</template>
