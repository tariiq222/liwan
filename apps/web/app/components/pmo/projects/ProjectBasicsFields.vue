<script setup lang="ts">
import type { ProjectBasicsDraft } from '@/utils/projectBasics'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'

type ProjectBasicsStep = 'basics' | 'goals'

const draft = defineModel<ProjectBasicsDraft>({ required: true })
const props = defineProps<{
  disabled?: boolean
  requireManager?: boolean
  requireEndDate?: boolean
  managerName?: string | null
  errors?: { name?: string; user_id?: string; date_end?: string }
  activeStep?: ProjectBasicsStep
}>()
const { t } = useI18n()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const isStepped = computed(() => props.activeStep !== undefined)
const details = ref(false)
const removing = ref<number | null>(null)
const measurementRows = ref<number[]>([])
let nextObjectiveKey = 1
const objectiveKeys = new WeakMap<object, number>()
function objectiveKey(row: object): number {
  let id = objectiveKeys.get(row)
  if (!id) {
    id = nextObjectiveKey++
    objectiveKeys.set(row, id)
  }
  return id
}
function removeObjective(index: number, key: number) {
  draft.value.objectives.splice(index, 1)
  measurementRows.value = measurementRows.value.filter(id => id !== key)
  removing.value = null
}
watch(() => draft.value.date_start, value => { if (value) details.value = true }, {immediate:true})
watch(() => props.errors, value => {
  if (value?.user_id || value?.date_end) details.value = true
}, { deep: true })
const locked = computed(() => !hydrated.value || props.disabled)
function addObjective() { draft.value.objectives.push({ goal: '', metric: '', target: '' }) }
</script>
<template>
  <div class="grid gap-(--liwan-gap-card)" data-testid="project-basics-fields">
    <div v-show="!isStepped || props.activeStep === 'basics'" class="grid gap-(--liwan-gap-card)" data-testid="project-basics-step-basics">
      <UFormField :label="t('projects.charter.fields.name')" :error="props.errors?.name" required>
        <UInput v-model="draft.name" class="w-full" :disabled="locked" required maxlength="255" data-testid="project-create-name" />
      </UFormField>
      <UFormField :label="t('projects.charter.fields.description')">
        <UTextarea v-model="draft.description" class="w-full" :disabled="locked" :rows="3" />
      </UFormField>
      <template v-if="isStepped">
        <UFormField :label="t('projects.charter.fields.manager')" :error="props.errors?.user_id" :help="supportReason" :required="requireManager && !supportLocked">
          <SharedPersonPicker :model-value="draft.user_id" value-key="user_id" :known="draft.user_id && managerName ? [{id: draft.user_id, name: managerName}] : []" :disabled="locked || supportLocked" :aria-label="t('projects.charter.fields.manager')" :aria-required="requireManager && !supportLocked" data-testid="project-create-manager" @resolve="people => draft.user_id = people[0]?.id ?? null" />
        </UFormField>
        <div class="liwan-auto-grid gap-(--liwan-gap-card)">
          <UFormField :label="t('projects.charter.fields.date_start')">
            <SharedDateField v-model="draft.date_start" :disabled="locked" :aria-label="t('projects.charter.fields.date_start')" data-testid="project-create-start-date" />
          </UFormField>
          <UFormField :label="t('projects.charter.fields.date_end')" :error="props.errors?.date_end" :required="requireEndDate">
            <SharedDateField v-model="draft.date_end" :disabled="locked" :aria-label="t('projects.charter.fields.date_end')" :aria-required="requireEndDate" data-testid="project-create-end-date" />
          </UFormField>
        </div>
      </template>
    </div>
    <div v-show="!isStepped || props.activeStep === 'goals'" class="grid gap-(--liwan-gap-card)" data-testid="project-basics-step-goals">
      <SharedFormSection :title="t('projects.basics.objectives')">
        <SharedSubCard v-for="(objective, index) in draft.objectives" :key="objectiveKey(objective)">
          <div class="grid gap-(--liwan-gap-card)">
            <UFormField :label="t('projects.basics.goal')"><UTextarea v-model="objective.goal" class="w-full" :disabled="locked" :rows="2" :data-testid="`project-objective-${index}`" /></UFormField>
            <div v-if="measurementRows.includes(objectiveKey(objective)) || objective.metric || objective.target" class="liwan-auto-grid gap-(--liwan-gap-card)">
              <UFormField :label="t('projects.basics.metric')"><UInput v-model="objective.metric" class="w-full" :disabled="locked" /></UFormField>
              <UFormField :label="t('projects.basics.target')"><UInput v-model="objective.target" class="w-full" :disabled="locked" /></UFormField>
            </div>
            <UButton v-else type="button" color="neutral" variant="link" :disabled="locked" :label="t('projects.basics.addMeasurement')" @click="measurementRows.push(objectiveKey(objective))" />
            <SharedInlineConfirm v-if="removing === objectiveKey(objective)" :title="t('projects.basics.removeGoal')" :confirm-label="t('app.confirm')" @cancel="removing = null" @confirm="removeObjective(index, objectiveKey(objective))" />
            <UButton v-else-if="draft.objectives.length > 1" type="button" color="neutral" variant="ghost" :disabled="locked" :label="t('projects.basics.removeGoal')" @click="removing = objectiveKey(objective)" />
          </div>
        </SharedSubCard>
        <UButton type="button" color="neutral" variant="outline" :disabled="locked" :label="t('projects.basics.addGoal')" data-testid="project-add-objective" @click="addObjective" />
      </SharedFormSection>
      <UFormField :label="t('projects.basics.successCriteria')" :description="t('projects.basics.successHint')">
        <UTextarea v-model="draft.success_criteria" class="w-full" :disabled="locked" :rows="3" data-testid="project-success-criteria" />
      </UFormField>
    </div>
    <template v-if="!isStepped">
      <UButton type="button" color="neutral" variant="link" :disabled="locked" :aria-expanded="details" :label="t('projects.basics.details')" @click="details = !details" />
      <UFormField v-if="details || requireManager && !supportLocked && !draft.user_id" :label="t('projects.charter.fields.manager')" :error="props.errors?.user_id" :help="supportReason" :required="requireManager && !supportLocked">
        <SharedPersonPicker :model-value="draft.user_id" value-key="user_id" :known="draft.user_id && managerName ? [{id: draft.user_id, name: managerName}] : []" :disabled="locked || supportLocked" :aria-label="t('projects.charter.fields.manager')" :aria-required="requireManager && !supportLocked" data-testid="project-create-manager" @resolve="people => draft.user_id = people[0]?.id ?? null" />
      </UFormField>
      <UFormField v-if="details" :label="t('projects.charter.fields.date_start')">
        <SharedDateField v-model="draft.date_start" :disabled="locked" :aria-label="t('projects.charter.fields.date_start')" data-testid="project-create-start-date" />
      </UFormField>
      <UFormField v-if="details || requireEndDate" :label="t('projects.charter.fields.date_end')" :error="props.errors?.date_end" :required="requireEndDate">
        <SharedDateField v-model="draft.date_end" :disabled="locked" :aria-label="t('projects.charter.fields.date_end')" :aria-required="requireEndDate" data-testid="project-create-end-date" />
      </UFormField>
    </template>
  </div>
</template>
