<script setup lang="ts">
import { OperationStageApprovalModeSchema, type OperationProcess, type OperationProcessBody, type PersonRef } from '@liwan/contracts'
import { joinList } from '@/utils/listFormat'
import { createOperationSubmitGuard, operationErrorKey, processFormErrors, processStepBody } from '@/composables/operations/forms'
import { useOperationExecutionKinds, useOperationReviewerResolvers } from '@/composables/operations/useOperations'

type ProcessStep = 'details' | 'stages'

const props = defineProps<{ process?: OperationProcess; lockedKind?: { key: string; label: string }; resolversPath?: string; disabled?: boolean; backTo: string; activeStep?: ProcessStep; refresh?: () => Promise<OperationProcess>; save: (body: OperationProcessBody) => Promise<OperationProcess> }>()
const emit = defineEmits<{ saved: [process: OperationProcess]; next: []; prev: []; 'error-step': [step: ProcessStep] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const isStepped = computed(() => props.activeStep !== undefined)
const name = ref(props.process?.name ?? '')
const description = ref(props.process?.description ?? '')
const purpose = ref(props.process?.purpose ?? 'work')
const purposeItems = computed(() => ['work', 'employee'].map(value => ({ value, label: t(`operations.purposes.${value}`) })))
const stageApprovalMode = ref(props.process?.stage_approval_mode ?? 'per_stage')
const stageApprovalModeItems = computed(() => OperationStageApprovalModeSchema.options.map(value => ({ value, label: t(`operations.stageApprovalModes.${value}`) })))
const executionKind = ref(props.process?.execution_kind ?? 'approval')
const acceptedRevision = ref(props.process?.revision)
type StageState = { name: string; reviewer_ids: number[]; reviewers: PersonRef[]; resolver: string | null; resolver_label: string | null }
const NAMED = 'named'
const blankStage = (): StageState => ({ name: '', reviewer_ids: [], reviewers: [], resolver: null, resolver_label: null })
const stageState = (step: OperationProcess['steps'][number]): StageState => ({ name: step.name, reviewer_ids: [...step.reviewer_ids], reviewers: [...step.reviewers], resolver: step.resolver, resolver_label: step.resolver_label })
const steps = ref<StageState[]>((props.process?.steps ?? [undefined]).map(step => step ? stageState(step) : blankStage()))
const ineligibleIds = ref(new Set((props.process?.steps ?? []).flatMap(step => step.ineligible_reviewer_ids)))
function ineligibleHint(step: StageState) {
  const people = step.reviewers.filter(person => step.reviewer_ids.includes(person.user_id) && ineligibleIds.value.has(person.user_id))
  return people.length ? t('operations.ineligibleReviewers', { names: joinList(people.map(person => person.name), t) }) : undefined
}
const kinds = useOperationExecutionKinds(() => !props.lockedKind)
const resolvers = useOperationReviewerResolvers(() => executionKind.value, props.resolversPath)
// A stage names its reviewers or hands them to a rule the server offers for this result; a stage already on a rule the list no longer offers keeps showing it.
function sourceItems(step: StageState) {
  const offered = (resolvers.data.value?.items ?? []).map(item => ({ value: item.key, label: item.label }))
  const known = !step.resolver || offered.some(item => item.value === step.resolver)
  return [{ value: NAMED, label: t('operations.namedReviewers') }, ...offered, ...(known ? [] : [{ value: step.resolver!, label: step.resolver_label ?? step.resolver! }])]
}
const showSource = (step: StageState) => !!step.resolver || !!resolvers.data.value?.items.length
function setSource(index: number, value: string) { if (!disabled.value) steps.value[index]!.resolver = value === NAMED ? null : value }
const attempted = ref(false)
const detailsAttempted = ref(false)
const stagesAttempted = ref(false)
const error = ref<unknown>(null)
const reloadRequested = ref(false)
const gate = createOperationSubmitGuard()
const pending = gate.pending
function snapshot() { return JSON.stringify([name.value, description.value, purpose.value, stageApprovalMode.value, executionKind.value, steps.value.map(step => [step.name, step.reviewer_ids, step.resolver])]) }
const baseline = ref(snapshot())
const dirty = computed(() => snapshot() !== baseline.value)
const errors = computed(() => processFormErrors({ name: name.value, steps: steps.value }))
const DETAILS_SERVER_FIELDS = new Set(['name', 'description', 'purpose', 'execution_kind'])
function stepForServerField(field: string | undefined): ProcessStep | null {
  if (!field) return null
  if (DETAILS_SERVER_FIELDS.has(field)) return 'details'
  if (field === 'steps' || field === 'stage_approval_mode' || field.startsWith('steps.')) return 'stages'
  return null
}
function fieldError(field: string) {
  const showClient = attempted.value || (field === 'name' ? detailsAttempted.value : stagesAttempted.value)
  const client = showClient ? errors.value[field] : undefined
  const server = error.value as { field?: string; message?: string } | null
  return client ? t(`operations.errors.${client}`) : server?.field === field ? server.message : undefined
}
const disabled = computed(() => !hydrated.value || pending.value || props.disabled)
const kindUnavailable = computed(() => !props.lockedKind && (kinds.isPending.value || !!kinds.error.value))
const kindItems = computed(() => (kinds.data.value?.items ?? []).map(kind => ({ value: kind.key, label: kind.label })))
function move(index: number, delta: number) {
  if (disabled.value) return
  const next = index + delta
  if (next < 0 || next >= steps.value.length) return
  const current = steps.value[index]!
  steps.value[index] = steps.value[next]!
  steps.value[next] = current
}
function setReviewers(index: number, value: number | number[] | null) { if (!disabled.value) steps.value[index]!.reviewer_ids = Array.isArray(value) ? value : [] }
function validateStep(target: ProcessStep): boolean {
  if (target === 'details') {
    detailsAttempted.value = true
    return !errors.value.name
  }
  stagesAttempted.value = true
  return !errors.value.steps && !Object.keys(errors.value).some(key => key.startsWith('steps.'))
}
async function submit() {
  if (disabled.value || kindUnavailable.value) return
  attempted.value = true
  if (isStepped.value) {
    if (!validateStep('details')) {
      emit('error-step', 'details')
      return
    }
    if (!validateStep('stages')) return
  } else if (Object.keys(errors.value).length) {
    return
  }
  await gate.run(async () => {
    error.value = null
    try {
      const body: OperationProcessBody = { name: name.value.trim(), description: description.value, purpose: purpose.value, stage_approval_mode: stageApprovalMode.value, execution_kind: executionKind.value, steps: steps.value.map(processStepBody) }
      if (props.process) body.revision = acceptedRevision.value
      const process = await props.save(body)
      acceptedRevision.value = process.revision
      ineligibleIds.value = new Set(process.steps.flatMap(step => step.ineligible_reviewer_ids))
      baseline.value = snapshot()
      await nextTick()
      emit('saved', process)
    } catch (e) {
      error.value = e
      if (isStepped.value) {
        const targetStep = stepForServerField((e as { field?: string } | null)?.field)
        if (targetStep) emit('error-step', targetStep)
      }
    }
  })
}
function onFormSubmit() {
  if (disabled.value || kindUnavailable.value) return
  if (isStepped.value && props.activeStep !== 'stages') {
    emit('next')
    return
  }
  return submit()
}
async function requestReload() {
  if (dirty.value) reloadRequested.value = true
  else await reload()
}
async function reload() {
  if (disabled.value || !props.refresh) return
  await gate.run(async () => {
    try {
      const current = await props.refresh!()
      name.value = current.name; description.value = current.description; executionKind.value = current.execution_kind; purpose.value = current.purpose; stageApprovalMode.value = current.stage_approval_mode
      steps.value = current.steps.map(stageState)
      acceptedRevision.value = current.revision
      ineligibleIds.value = new Set(current.steps.flatMap(step => step.ineligible_reviewer_ids))
      baseline.value = snapshot(); error.value = null; attempted.value = false; detailsAttempted.value = false; stagesAttempted.value = false; reloadRequested.value = false
    } catch (e) { error.value = e }
  })
}
defineExpose({ validateStep, submit, isPending: pending })
</script>
<template>
  <form class="liwan-form" novalidate data-testid="operations-process-form" @submit.prevent="onFormSubmit">
    <SharedUnsavedChanges :dirty="dirty" />
    <UAlert v-if="process?.state === 'published'" color="warning" :title="t('operations.editPublishedNotice')" />
    <UAlert v-if="error || (!lockedKind && kinds.error.value)" role="alert" color="error" variant="subtle" :title="t(`operations.errors.${operationErrorKey(error ?? kinds.error.value)}`)" data-testid="operations-process-error"><template v-if="refresh && operationErrorKey(error) === 'conflict'" #actions><UButton color="neutral" variant="outline" :disabled="disabled" :label="t('operations.refresh')" @click="requestReload" /></template></UAlert>
    <SharedInlineConfirm v-if="reloadRequested" :title="t('operations.reloadDraft')" :description="t('operations.reloadDraftHelp')" :confirm-label="t('operations.refresh')" color="warning" :disabled="disabled" :pending="pending" @confirm="reload" @cancel="reloadRequested = false" />
    <div v-show="!isStepped || props.activeStep === 'details'" data-testid="operations-process-step-details">
      <SharedFormSection panel :title="t('operations.processInformation')">
        <div class="grid gap-4"><UFormField name="name" :label="t('operations.name')" required :error="fieldError('name')"><UInput v-model="name" class="w-full" :disabled="disabled" required /></UFormField><UFormField name="description" :label="t('operations.description')" :error="fieldError('description')"><UTextarea v-model="description" class="w-full" :rows="4" :disabled="disabled" /></UFormField><UFormField v-if="!lockedKind" name="purpose" :label="t('operations.purpose')" :description="t('operations.purposeHint')" :error="fieldError('purpose')"><USelect v-model="purpose" :items="purposeItems" class="w-full" :disabled="disabled" /></UFormField><UFormField v-if="!lockedKind" name="execution_kind" :label="t('operations.result')" :error="fieldError('execution_kind')"><USelect v-model="executionKind" :items="kindItems" class="w-full" :disabled="disabled || kinds.isPending.value || !!kinds.error.value" /></UFormField></div>
      </SharedFormSection>
    </div>
    <div v-show="!isStepped || props.activeStep === 'stages'" data-testid="operations-process-step-stages">
      <SharedFormSection panel :title="t('operations.stages')" :description="t('operations.stageOrderHelp')">
        <div class="space-y-3">
        <UFormField name="stage_approval_mode" :label="t('operations.stageApprovalMode')" :description="t('operations.stageApprovalModeHint')" :error="fieldError('stage_approval_mode')"><USelect v-model="stageApprovalMode" :items="stageApprovalModeItems" class="w-full" :disabled="disabled" /></UFormField>
        <ol class="space-y-3"><SharedSubCard v-for="(step, index) in steps" :key="index" as="li" class="space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2"><h3 class="text-sm font-semibold text-highlighted">{{ t('operations.stageNumber', { number: index + 1 }) }}</h3><div class="flex gap-1"><UButton type="button" color="neutral" variant="ghost" square icon="i-lucide-arrow-up" :aria-label="t('operations.moveUp')" :disabled="disabled || index === 0" @click="move(index, -1)" /><UButton type="button" color="neutral" variant="ghost" square icon="i-lucide-arrow-down" :aria-label="t('operations.moveDown')" :disabled="disabled || index === steps.length - 1" @click="move(index, 1)" /><UButton type="button" color="error" variant="ghost" square icon="i-lucide-trash-2" :aria-label="t('operations.removeStage')" :disabled="disabled" @click="steps.splice(index, 1)" /></div></div>
          <UFormField :name="`steps.${index}.name`" :label="t('operations.stageName')" required :error="fieldError(`steps.${index}.name`)"><UInput v-model="step.name" class="w-full" :disabled="disabled" /></UFormField>
          <UFormField v-if="showSource(step)" :name="`steps.${index}.resolver`" :label="t('operations.reviewerSource')"><USelect :model-value="step.resolver ?? NAMED" :items="sourceItems(step)" class="w-full" :disabled="disabled" :aria-label="t('operations.reviewerSource')" @update:model-value="value => setSource(index, String(value))" /></UFormField>
          <UFormField v-if="!step.resolver" :name="`steps.${index}.reviewer_ids`" :label="t('operations.reviewers')" required :error="fieldError(`steps.${index}.reviewer_ids`)" :help="ineligibleHint(step)"><SharedPersonPicker :model-value="step.reviewer_ids" multiple value-key="user_id" :known="step.reviewers" :disabled="disabled" :aria-label="t('operations.reviewers')" @update:model-value="value => setReviewers(index, value)" /></UFormField>
        </SharedSubCard></ol>
        <p v-if="fieldError('steps')" role="alert" class="text-sm text-error">{{ fieldError('steps') }}</p>
        <UButton type="button" color="neutral" variant="outline" icon="i-lucide-plus" :disabled="disabled" :label="t('operations.addStage')" @click="steps.push(blankStage())" />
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
          :to="backTo" :disabled="!hydrated || pending" :label="t('operations.cancel')"
          data-testid="operations-process-cancel"
        />
        <template v-else>
          <UButton
            type="button"
            color="neutral"
            variant="outline"
            icon="i-lucide-arrow-left"
            :ui="{ leadingIcon: 'rtl:rotate-180' }"
            :disabled="disabled"
            :label="t('states.previous')"
            data-testid="operations-process-prev"
            @click="emit('prev')"
          />
          <UButton
            type="button"
            color="neutral"
            variant="ghost"
            :to="backTo" :disabled="!hydrated || pending" :label="t('operations.cancel')"
            data-testid="operations-process-cancel"
          />
        </template>
      </div>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton
          v-if="props.activeStep !== 'stages'"
          type="submit"
          color="primary"
          trailing-icon="i-lucide-arrow-right"
          :ui="{ trailingIcon: 'rtl:rotate-180' }"
          :disabled="disabled || kindUnavailable"
          :label="t('states.next')"
          data-testid="operations-process-next"
        />
        <UButton
          v-else
          type="submit"
          color="primary"
          icon="i-lucide-check"
          :disabled="disabled || kindUnavailable"
          :loading="pending"
          :label="t(process ? 'operations.save' : 'operations.create')"
          data-testid="operations-process-submit"
        />
      </div>
    </SharedFormActions>
    <SharedFormActions v-else><div class="ms-auto flex flex-wrap gap-2"><UButton type="button" color="neutral" variant="outline" :to="backTo" :disabled="!hydrated || pending" :label="t('operations.cancel')" /><UButton type="submit" :disabled="disabled || kindUnavailable" :loading="pending" :label="t(process ? 'operations.save' : 'operations.create')" data-testid="operations-process-submit" /></div></SharedFormActions>
  </form>
</template>
