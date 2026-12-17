<script setup lang="ts">
import {
  OperationStageApprovalModeSchema,
  type FinanceApprovalProcessEditor,
  type FinanceApprovalProcessEditorPatch,
  type FinancePostingKind,
  type PersonRef,
} from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { joinList } from '@/utils/listFormat'

const props = defineProps<{
  process: FinanceApprovalProcessEditor
  kind: FinancePostingKind
  resolvers: readonly { key: 'finance_reviewers'; label: string }[]
  backTo: string
  disabled?: boolean
  refresh?: () => Promise<FinanceApprovalProcessEditor>
  save: (body: FinanceApprovalProcessEditorPatch) => Promise<FinanceApprovalProcessEditor>
}>()

const emit = defineEmits<{ saved: [process: FinanceApprovalProcessEditor] }>()
const { t } = useI18n()
const hydrated = useHydrated()

type StageState = {
  name: string
  reviewer_ids: number[]
  reviewers: PersonRef[]
  resolver: 'finance_reviewers' | null
  resolver_label: string | null
}

const NAMED = '__named__'
const blankStage = (): StageState => ({ name: '', reviewer_ids: [], reviewers: [], resolver: null, resolver_label: null })
const stageFrom = (step: FinanceApprovalProcessEditor['steps'][number]): StageState => ({
  name: step.name,
  reviewer_ids: [...step.reviewer_ids],
  reviewers: [...step.reviewers],
  resolver: step.resolver,
  resolver_label: step.resolver_label,
})

const name = ref(props.process.name)
const description = ref(props.process.description)
const stageApprovalMode = ref(props.process.stage_approval_mode)
const acceptedRevision = ref(props.process.revision)
const steps = ref<StageState[]>(props.process.steps.length ? props.process.steps.map(stageFrom) : [blankStage()])
const ineligibleIds = ref(new Set(props.process.steps.flatMap(step => step.ineligible_reviewer_ids)))

const stageApprovalModeItems = computed(() => OperationStageApprovalModeSchema.options.map(value => ({
  value,
  label: t(`finance.settings.approvals.editor.stageApprovalModes.${value}`),
})))

function sourceItems(step: StageState) {
  const offered = props.resolvers.map(item => ({ value: item.key, label: item.label }))
  const known = !step.resolver || offered.some(item => item.value === step.resolver)
  return [
    { value: NAMED, label: t('finance.settings.approvals.editor.namedReviewers') },
    ...offered,
    ...(known ? [] : [{ value: step.resolver!, label: step.resolver_label ?? step.resolver! }]),
  ]
}

const showSource = (step: StageState) => !!step.resolver || props.resolvers.length > 0

function setSource(index: number, value: string) {
  if (!disabled.value) steps.value[index]!.resolver = value === NAMED ? null : (value as 'finance_reviewers')
}

function ineligibleHint(step: StageState) {
  const people = step.reviewers.filter(person => step.reviewer_ids.includes(person.user_id) && ineligibleIds.value.has(person.user_id))
  return people.length ? t('finance.settings.approvals.editor.ineligibleReviewers', { names: joinList(people.map(person => person.name), t) }) : undefined
}

const attempted = ref(false)
const pending = ref(false)
const error = ref<unknown>(null)
const reloadRequested = ref(false)

function snapshot() {
  return JSON.stringify([
    name.value,
    description.value,
    stageApprovalMode.value,
    steps.value.map(step => [step.name, step.reviewer_ids, step.resolver]),
  ])
}

const baseline = ref(snapshot())
const dirty = computed(() => snapshot() !== baseline.value)
const disabled = computed(() => !hydrated.value || pending.value || !!props.disabled)

const clientErrors = computed(() => {
  const result: Record<string, string> = {}
  if (!name.value.trim()) result.name = 'required'
  if (!steps.value.length) result.steps = 'stepsRequired'
  steps.value.forEach((step, index) => {
    if (!step.name.trim()) result[`steps.${index}.name`] = 'required'
    if (!step.resolver && (!step.reviewer_ids.length || step.reviewer_ids.some(id => !Number.isInteger(id) || id < 1))) {
      result[`steps.${index}.reviewer_ids`] = 'reviewersRequired'
    }
  })
  return result
})

function fieldError(field: string) {
  const client = attempted.value ? clientErrors.value[field] : undefined
  if (client) return t(`finance.settings.approvals.editor.errors.${client}`)
  if (error.value instanceof ApiError && error.value.field === field) return error.value.message
  return undefined
}

const isConflict = computed(() => error.value instanceof ApiError && error.value.status === 409)
const errorMessage = computed(() => {
  if (!error.value) return ''
  if (isConflict.value) return t('finance.settings.approvals.editor.errors.conflict')
  if (error.value instanceof ApiError) return error.value.message
  return t('finance.settings.approvals.editor.errors.save')
})

function move(index: number, delta: number) {
  if (disabled.value) return
  const next = index + delta
  if (next < 0 || next >= steps.value.length) return
  const current = steps.value[index]!
  steps.value[index] = steps.value[next]!
  steps.value[next] = current
}

function setReviewers(index: number, value: number | number[] | null) {
  if (!disabled.value) steps.value[index]!.reviewer_ids = Array.isArray(value) ? value : []
}

async function submit() {
  if (disabled.value) return
  attempted.value = true
  if (Object.keys(clientErrors.value).length) return
  pending.value = true
  error.value = null
  try {
    const body: FinanceApprovalProcessEditorPatch = {
      process_id: props.process.id,
      revision: acceptedRevision.value,
      name: name.value.trim(),
      description: description.value,
      stage_approval_mode: stageApprovalMode.value,
      steps: steps.value.map(step => ({
        name: step.name.trim(),
        reviewer_ids: step.resolver ? [] : [...new Set(step.reviewer_ids)],
        resolver: step.resolver ?? null,
      })),
    }
    const saved = await props.save(body)
    acceptedRevision.value = saved.revision
    ineligibleIds.value = new Set(saved.steps.flatMap(step => step.ineligible_reviewer_ids))
    baseline.value = snapshot()
    await nextTick()
    emit('saved', saved)
  } catch (cause) {
    error.value = cause
  } finally {
    pending.value = false
  }
}

async function requestReload() {
  if (dirty.value) reloadRequested.value = true
  else await reload()
}

async function reload() {
  if (disabled.value || !props.refresh) return
  pending.value = true
  try {
    const current = await props.refresh()
    name.value = current.name
    description.value = current.description
    stageApprovalMode.value = current.stage_approval_mode
    steps.value = current.steps.map(stageFrom)
    acceptedRevision.value = current.revision
    ineligibleIds.value = new Set(current.steps.flatMap(step => step.ineligible_reviewer_ids))
    baseline.value = snapshot()
    error.value = null
    attempted.value = false
    reloadRequested.value = false
  } catch (cause) {
    error.value = cause
  } finally {
    pending.value = false
  }
}
</script>

<template>
  <form class="liwan-form" novalidate data-testid="finance-approval-process-form" @submit.prevent="submit">
    <SharedUnsavedChanges :dirty="dirty" />
    <UAlert color="warning" variant="subtle" icon="i-lucide-info" :title="t('finance.settings.approvals.editor.publishedNotice')" />

    <SharedFormSection panel :title="t('finance.settings.approvals.editor.infoTitle')">
      <div class="grid gap-4">
        <UFormField name="name" :label="t('finance.settings.approvals.editor.name')" required :error="fieldError('name')">
          <UInput v-model="name" class="w-full" :disabled="disabled" required data-testid="finance-process-name" />
        </UFormField>
        <UFormField name="description" :label="t('finance.settings.approvals.editor.description')" :error="fieldError('description')">
          <UTextarea v-model="description" class="w-full" :rows="3" :disabled="disabled" />
        </UFormField>
      </div>
    </SharedFormSection>

    <SharedFormSection panel :title="t('finance.settings.approvals.editor.stagesTitle')" :description="t('finance.settings.approvals.editor.stagesHint')">
      <div class="grid gap-3">
        <UFormField name="stage_approval_mode" :label="t('finance.settings.approvals.editor.stageApprovalMode')" :error="fieldError('stage_approval_mode')">
          <USelect v-model="stageApprovalMode" :items="stageApprovalModeItems" class="w-full" :disabled="disabled" data-testid="finance-process-stage-mode" />
        </UFormField>
        <ol class="grid gap-3">
          <SharedSubCard v-for="(step, index) in steps" :key="index" as="li" class="grid gap-3" :data-testid="`finance-process-stage-${index}`">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h3 class="text-sm font-semibold text-highlighted">{{ t('finance.settings.approvals.editor.stageNumber', { number: index + 1 }) }}</h3>
              <div class="flex gap-1">
                <UButton type="button" color="neutral" variant="ghost" square icon="i-lucide-arrow-up" :aria-label="t('finance.settings.approvals.editor.moveUp')" :disabled="disabled || index === 0" @click="move(index, -1)" />
                <UButton type="button" color="neutral" variant="ghost" square icon="i-lucide-arrow-down" :aria-label="t('finance.settings.approvals.editor.moveDown')" :disabled="disabled || index === steps.length - 1" @click="move(index, 1)" />
                <UButton type="button" color="error" variant="ghost" square icon="i-lucide-trash-2" :aria-label="t('finance.settings.approvals.editor.removeStage')" :disabled="disabled || steps.length <= 1" @click="steps.splice(index, 1)" />
              </div>
            </div>
            <UFormField :name="`steps.${index}.name`" :label="t('finance.settings.approvals.editor.stageName')" required :error="fieldError(`steps.${index}.name`)">
              <UInput v-model="step.name" class="w-full" :disabled="disabled" />
            </UFormField>
            <UFormField v-if="showSource(step)" :name="`steps.${index}.resolver`" :label="t('finance.settings.approvals.editor.reviewerSource')">
              <USelect :model-value="step.resolver ?? NAMED" :items="sourceItems(step)" class="w-full" :disabled="disabled" :aria-label="t('finance.settings.approvals.editor.reviewerSource')" @update:model-value="value => setSource(index, String(value))" />
            </UFormField>
            <UFormField v-if="!step.resolver" :name="`steps.${index}.reviewer_ids`" :label="t('finance.settings.approvals.editor.reviewers')" required :error="fieldError(`steps.${index}.reviewer_ids`)" :help="ineligibleHint(step)">
              <SharedPersonPicker :model-value="step.reviewer_ids" multiple value-key="user_id" :known="step.reviewers" :disabled="disabled" :aria-label="t('finance.settings.approvals.editor.reviewers')" @update:model-value="value => setReviewers(index, value)" />
            </UFormField>
          </SharedSubCard>
        </ol>
        <p v-if="fieldError('steps')" role="alert" class="text-sm text-error">{{ fieldError('steps') }}</p>
        <div>
          <UButton type="button" color="neutral" variant="outline" icon="i-lucide-plus" :disabled="disabled" :label="t('finance.settings.approvals.editor.addStage')" data-testid="finance-process-add-stage" @click="steps.push(blankStage())" />
        </div>
      </div>
    </SharedFormSection>

    <UAlert v-if="errorMessage" role="alert" color="error" variant="subtle" :title="errorMessage" data-testid="finance-process-error">
      <template v-if="refresh && isConflict" #actions>
        <UButton color="neutral" variant="outline" :disabled="disabled" :label="t('app.retry')" @click="requestReload" />
      </template>
    </UAlert>

    <SharedInlineConfirm
      v-if="reloadRequested"
      color="warning"
      :title="t('finance.settings.approvals.editor.reloadTitle')"
      :description="t('finance.settings.approvals.editor.reloadHint')"
      :confirm-label="t('app.retry')"
      :disabled="disabled"
      :pending="pending"
      @confirm="reload"
      @cancel="reloadRequested = false"
    />

    <SharedFormActions>
      <div class="ms-auto flex flex-wrap gap-2">
        <UButton type="button" color="neutral" variant="outline" :to="backTo" :disabled="disabled" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" :disabled="disabled" :loading="pending" :label="t('app.save')" data-testid="finance-process-save" />
      </div>
    </SharedFormActions>
  </form>
</template>
