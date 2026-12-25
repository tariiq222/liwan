<script setup lang="ts">
import type { ProjectCreate } from '@liwan/contracts'
import { useProjectCreateDefaults } from '@/composables/useProjectSettings'
import { useCreateProject } from '@/composables/useProjects'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'
import ProjectBasicsFields from './ProjectBasicsFields.vue'
import type { ProjectBasicsDraft } from '@/utils/projectBasics'
import ProjectCopyForm from './ProjectCopyForm.vue'
import { mayFinalizeCreate, projectBasicsFromAi, readAiDraft } from '@/utils/aiDraft'
import { parsePositiveId } from '@/utils/routeParams'
import { saveErrorMessage } from '@/utils/formFeedback'

const emit = defineEmits<{ created: [id: number]; copied: [id: number]; cancel: [] }>()
const { t } = useI18n()
const route = useRoute()
const hydrated = useHydrated()
const { locked: supportLocked } = useApprovalSettingsLock()
const copyFrom = computed(() => parsePositiveId(route.query.copyFrom))
const aiDraft = computed(() => hydrated.value && typeof route.query.aiDraft === 'string' ? readAiDraft(route.query.aiDraft) : null)
const { me } = useMe()
const { data: defaults, isPending: defaultsLoading, isError: defaultsFailed, refetch: refetchDefaults } = useProjectCreateDefaults()
const { mutateAsync: createProject, isPending: creating } = useCreateProject()
const draft = ref<ProjectBasicsDraft>({ name: '', description: '', objectives: [{goal:'',metric:'',target:''}], success_criteria: '', user_id: null, date_start: null, date_end: null })
const initialized = ref(false)
const appliedAi = ref(false)
const baseline = ref('')
const saved = ref(false)
const error = ref('')
const fieldErrors = ref<{ name?: string; user_id?: string; date_end?: string }>({})
const attested = ref(false)
const dirty = computed(() => initialized.value && !saved.value && JSON.stringify(draft.value) !== baseline.value)
const defaultManagerName = computed(() => me.value && draft.value.user_id === me.value.id ? me.value.name : null)
watch(() => draft.value.name, () => { if (fieldErrors.value.name) fieldErrors.value.name = undefined })
watch(() => draft.value.user_id, () => { if (fieldErrors.value.user_id) fieldErrors.value.user_id = undefined })
watch([() => draft.value.date_start, () => draft.value.date_end], () => { if (fieldErrors.value.date_end) fieldErrors.value.date_end = undefined })
watch([defaults, aiDraft], ([value, handoff]) => {
  if (!value) return
  if (!initialized.value) {
    draft.value.user_id = supportLocked.value ? null : value.default_manager_id
    initialized.value = true
    baseline.value = JSON.stringify(draft.value)
  }
  if (handoff && !appliedAi.value && !dirty.value) {
    const payload = handoff.payload
    draft.value = projectBasicsFromAi(payload, draft.value)
    appliedAi.value = true
    baseline.value = JSON.stringify(draft.value)
  }
}, {immediate:true,flush:'sync'})
function focusFirstError(field: 'name' | 'user_id' | 'date_end') {
  if (typeof document === 'undefined') return
  const selectors: Record<typeof field, string> = {
    name: '[data-testid="project-create-name"] input, input[data-testid="project-create-name"]',
    user_id: '[data-testid="project-create-manager"] input, [data-testid="project-create-manager"] button, [data-testid="project-create-manager"]',
    date_end: '[data-testid="project-create-end-date"] input, [data-testid="project-create-end-date"] button, [data-testid="project-create-end-date"]',
  }
  void nextTick(() => {
    const target = document.querySelector<HTMLElement>(selectors[field])
    target?.focus?.()
  })
}
async function submit() {
  if (!hydrated.value || creating.value || !defaults.value || saved.value || !mayFinalizeCreate(!!aiDraft.value, attested.value)) return
  error.value = ''
  const nextErrors: { name?: string; user_id?: string; date_end?: string } = {}
  if (!draft.value.name.trim()) nextErrors.name = t('projects.charter.errors.required')
  if (defaults.value.require_manager_on_create && !supportLocked.value && !draft.value.user_id) nextErrors.user_id = t('projects.create.managerRequired')
  if (defaults.value.require_end_date_on_create && !draft.value.date_end) nextErrors.date_end = t('projects.create.endDateRequired')
  else if (draft.value.date_start && !draft.value.date_end) nextErrors.date_end = t('projects.charter.errors.pair')
  fieldErrors.value = nextErrors
  const firstInvalid = (['name', 'user_id', 'date_end'] as const).find(key => Boolean(nextErrors[key]))
  if (firstInvalid) {
    focusFirstError(firstInvalid)
    return
  }
  const body: ProjectCreate = { name: draft.value.name.trim(), description: draft.value.description, ...(supportLocked.value ? {} : { user_id: draft.value.user_id }), objectives: draft.value.objectives.filter(row => row.goal.trim() || row.metric?.trim() || row.target?.trim()).map(row => ({...row})), success_criteria: draft.value.success_criteria, ...(draft.value.date_start ? {date_start:draft.value.date_start} : {}), ...(draft.value.date_end ? {date_end:draft.value.date_end} : {}) }
  try {
    const result = await createProject(body)
    saved.value = true
    await nextTick()
    emit('created', result.id)
  } catch (failure) {
    error.value = saveErrorMessage(failure, t('errors.generic'), t('errors.saveUncertain'))
  }
}
</script>
<template>
  <SharedFormSection v-if="copyFrom" :title="t('projects.copy.title')" :description="t('projects.copy.description')">
    <ProjectCopyForm :source-id="copyFrom" @created="emit('copied', $event)" @cancel="emit('cancel')" />
  </SharedFormSection>
  <SharedFormSection v-else :description="t('projects.basics.createHint')">
    <SharedUnsavedChanges :dirty="dirty" />
    <SharedLoadingSkeleton v-if="defaultsLoading && !defaults" variant="record" data-testid="project-create-loading" />
    <SharedErrorState
      v-else-if="defaultsFailed && !defaults"
      data-testid="project-create-defaults-error"
      :title="t('projects.create.defaultsError')"
      @retry="refetchDefaults()"
    />
    <form v-else class="liwan-form" data-testid="project-create-form" novalidate @submit.prevent="submit">
      <UAlert v-if="error" color="error" variant="subtle" :title="error" role="alert" data-testid="project-create-error" />
      <UBadge v-if="aiDraft" color="primary" variant="subtle">{{ t('projects.create.aiBadge') }}</UBadge>
      <ProjectBasicsFields v-model="draft" :errors="fieldErrors" :disabled="!defaults || creating" :require-manager="defaults?.require_manager_on_create" :manager-decides="defaults?.default_completion_approval === 'project_manager'" :require-end-date="defaults?.require_end_date_on_create" :manager-name="defaultManagerName" />
      <UCheckbox v-if="aiDraft" v-model="attested" :disabled="!hydrated || creating" :label="t('projects.create.aiAttest')" data-testid="project-create-attestation" />
      <SharedFormActions>
        <UButton type="button" color="neutral" variant="outline" :disabled="!hydrated || creating" :label="t('app.cancel')" @click="emit('cancel')" />
        <UButton type="submit" icon="i-lucide-plus" :disabled="!hydrated || !defaults || creating || saved || !!aiDraft && !attested" :loading="creating" :label="t('projects.create.createFinal')" data-testid="project-create-submit" />
      </SharedFormActions>
    </form>
  </SharedFormSection>
</template>
