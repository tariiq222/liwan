<script setup lang="ts">
import { ApiError } from '@/composables/useApi'
import { useProject, useProjects } from '@/composables/useProjects'
import { useMilestones } from '@/composables/useMilestones'
import { useCreateTask, useTransitionTask, useUpdateTask } from '@/composables/useTasks'
import { isDirtySnapshot } from '@/lib/formDirty'
import { validateTaskDates } from '@/utils/projectDateBounds'
import { buildTaskCreatePayload, validateTaskCreatePolicy, type TaskCreatePreset, type TaskDeliverable } from '@/utils/taskCreatePolicy'
import { plainTextToHtml } from '@/utils/htmlText'
import { deadlineFromDay, scheduledDeadlineFromDay } from './taskDeadline'

const props = defineProps<{
  mode?: 'default' | 'project'
  projectId?: number
  milestoneId?: number | null
  projectStart?: string | null
  projectEnd?: string | null
  canManage?: boolean
  // The board column the '+' was pressed in: applied to the new task right after it is created.
  preset?: TaskCreatePreset
}>()
const emit = defineEmits<{ created: [id: number]; cancel: [] }>()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const { data: projects, isLoading: projectsLoading } = useProjects()
const noProjectsAvailable = computed(() => !props.projectId && !projectsLoading.value && projects.value !== undefined && projects.value.length === 0)
const canCreateProject = computed(() => can('pmo.projects.create'))
const { mutateAsync, isPending } = useCreateTask()
const { mutateAsync: moveToStage } = useUpdateTask({ notifyErrors: false })
const { mutateAsync: transition } = useTransitionTask()
const toast = useToast()

const name = ref('')
const description = ref('')
const deliverables = ref<TaskDeliverable[]>([])
const projectSelectionTouched = ref(false)
const selectedProjectId = ref<number | undefined>(props.projectId)
const selectedMilestoneId = ref<number | undefined>(props.milestoneId ?? undefined)
const plannedStart = ref<string | null>(null)
const dateDeadline = ref<string | null>(null)
const error = ref<string | null>(null)
// Which field the current error belongs to, so it renders under that field.
// Errors without a visible owning field stay in the form-level alert.
const errorField = ref<string | null>(null)
const submitted = ref(false)
// Local required-field attempts must not mark the draft as successfully saved.
const requiredAttempted = ref(false)
const baseline = ref(JSON.stringify(['', '', [], props.projectId, props.milestoneId ?? undefined, '', '']))

const projectDetailId = computed(() => selectedProjectId.value ?? null)
const { data: selectedProject, isLoading: projectLoading, error: projectError, refetch: refetchProject } = useProject(projectDetailId)
const planningEnabled = computed(() => selectedProject.value?.tools.planning.enabled === true)
const milestoneProjectId = computed(() => planningEnabled.value ? projectDetailId.value : null)
const { data: milestones, isLoading: milestonesLoading, error: milestonesError } = useMilestones(milestoneProjectId)
const milestoneOptions = computed(() => planningEnabled.value ? milestones.value ?? [] : [])
const selectedMilestone = computed(() => milestoneOptions.value.find(item => item.id === selectedMilestoneId.value))
const projectStart = computed(() => props.projectStart ?? selectedProject.value?.date_start ?? null)
const projectEnd = computed(() => props.projectEnd ?? selectedProject.value?.date_end ?? null)
const guided = computed(() => props.projectId !== undefined)
const canManageDates = computed(() => props.canManage ?? selectedProject.value?.can_manage === true)
const hasDatedMilestones = computed(() => milestoneOptions.value.some(item => !!item.start_date && !!item.deadline))
const policyError = computed(() => validateTaskCreatePolicy({
  guided: guided.value,
  canManage: canManageDates.value,
  projectReady: !!selectedProject.value && !projectError.value,
  projectLoading: projectLoading.value,
  milestonesLoading: planningEnabled.value && milestonesLoading.value,
  milestonesFailed: planningEnabled.value && !!milestonesError.value,
  hasDatedMilestones: hasDatedMilestones.value,
  selectedMilestone: !!selectedMilestone.value,
  plannedStart: plannedStart.value || null,
  dateDeadline: dateDeadline.value,
}))
const projectQuick = computed(() => props.mode === 'project')
// Non-quick hosts never collapse; quick-create starts folded.
const optionalOpen = ref(props.mode !== 'project')
// Guided creation in a project with dated milestones requires a milestone and both dates.
const scheduleRequired = computed(() => planningEnabled.value && guided.value && hasDatedMilestones.value)

function state() {
  return JSON.stringify([name.value, description.value, deliverables.value, selectedProjectId.value, selectedMilestoneId.value, plannedStart.value, dateDeadline.value])
}

const hasDraftValues = computed(() => Boolean(
  name.value.trim()
  || description.value.trim()
  || deliverables.value.length
  || selectedMilestoneId.value !== undefined
  || plannedStart.value
  || dateDeadline.value
  || projectSelectionTouched.value,
))

const dirty = computed(() => isDirtySnapshot(baseline.value, state(), submitted.value))

function seedProjectSelection() {
    if (props.projectId) selectedProjectId.value = props.projectId
    else if (!selectedProjectId.value) selectedProjectId.value = projects.value?.[0]?.id
    // A project refetch can retrigger this watcher while a user is still
    // drafting content. Keep that draft dirty until it is submitted.
    if (!hasDraftValues.value && !submitted.value) baseline.value = state()
}
watch(
  () => [props.projectId, projects.value] as const,
  seedProjectSelection,
  { immediate: true, flush: 'sync' },
)

watch([() => props.milestoneId, milestoneOptions, selectedProjectId], () => {
  if (props.milestoneId && props.projectId && selectedProjectId.value === props.projectId) selectedMilestoneId.value = props.milestoneId
  if (planningEnabled.value && selectedMilestoneId.value && !selectedMilestone.value) selectedMilestoneId.value = undefined
})

const lockedProjectName = computed(() => projects.value?.find((p) => p.id === props.projectId)?.name ?? '')
const dateError = computed(() => !planningEnabled.value ? null : validateTaskDates({
  milestoneStart: selectedMilestone.value?.start_date ?? projectStart.value,
  milestoneDeadline: selectedMilestone.value?.deadline ?? projectEnd.value,
  plannedStart: plannedStart.value || null,
  dateDeadline: dateDeadline.value,
}))

function dateErrorText(key: string): string {
  return t(`tasks.schedule.${key.split('.').pop()}`)
}

function addDeliverable() {
  deliverables.value.push({ name: '', done: false })
}

function removeDeliverable(index: number) {
  deliverables.value.splice(index, 1)
}

function selectProject(value: unknown) {
  projectSelectionTouched.value = true
  selectedProjectId.value = value ? Number(value) : undefined
}

const visibleErrorFields = computed(() => {
  const fields = ['name', 'project_id']
  if (canManageDates.value) fields.push('date_deadline')
  if (canManageDates.value && planningEnabled.value) fields.push('planned_start')
  if (planningEnabled.value && selectedProjectId.value && canManageDates.value) fields.push('milestone_id')
  return fields
})
const generalError = computed(() => errorField.value && visibleErrorFields.value.includes(errorField.value) ? null : error.value)

function fieldError(field: string): string | undefined {
  if (requiredAttempted.value) {
    if (field === 'name') return !name.value.trim() ? t('tasks.nameRequired') : undefined
    if (field === 'project_id') return !selectedProjectId.value ? t('tasks.projectRequired') : undefined
  }
  return errorField.value === field && visibleErrorFields.value.includes(field) ? error.value ?? undefined : undefined
}

function policyErrorField(key: string): string | null {
  if (key === 'tasks.milestoneRequired') return 'milestone_id'
  if (key === 'tasks.scheduleRequired') return plannedStart.value ? 'date_deadline' : 'planned_start'
  return null
}

function focusError() {
  if (typeof document === 'undefined') return
  const ids: Record<string, string> = { name: 'new-task-name', project_id: 'new-task-project', milestone_id: 'new-task-milestone', planned_start: 'new-task-planned-start', date_deadline: 'new-task-deadline' }
  void nextTick(() => { document.getElementById(ids[errorField.value ?? ''] ?? '')?.focus() })
}
// The create endpoint takes neither a stage nor a state, so the column preset goes through the two existing
// endpoints after the task exists. A refused step leaves the task created and tells the user.
async function applyPreset(id: number) {
  const { state, stage } = props.preset ?? {}
  try {
    if (stage) await moveToStage({ id, patch: stage.kind === 'personal' ? { personal_stage_type_id: stage.id } : { stage_id: stage.id } })
    if (state) await transition({ id, state })
  } catch {
    toast.add({ title: t('tasks.createPresetFailed'), color: 'warning' })
  }
}
let submitting = false
async function submit() {
  if (!hydrated.value || isPending.value || submitting) return
  requiredAttempted.value = true
  error.value = null
  errorField.value = null
  const trimmed = name.value.trim()
  if (!trimmed || !selectedProjectId.value) {
    errorField.value = !trimmed ? 'name' : 'project_id'
    error.value = t(!trimmed ? 'tasks.nameRequired' : 'tasks.projectRequired')
    focusError()
    return
  }
  requiredAttempted.value = false
  if (policyError.value) {
    error.value = t(policyError.value)
    errorField.value = policyErrorField(policyError.value)
    focusError()
    return
  }
  if (dateError.value) {
    error.value = dateErrorText(dateError.value)
    errorField.value = dateError.value.startsWith('task.start') ? 'planned_start' : 'date_deadline'
    focusError()
    return
  }
  submitting = true
  try {
    const descriptionText = description.value.trim()
    const created = await mutateAsync(buildTaskCreatePayload({
      name: trimmed,
      projectId: selectedProjectId.value,
      milestoneId: planningEnabled.value ? selectedMilestoneId.value : undefined,
      plannedStart: planningEnabled.value ? plannedStart.value || undefined : undefined,
      // With planning on, the server checks the milestone and schedule bounds on the deadline's UTC date, while the
      // viewer reads the local one: the helper keeps the picked day in both. Without planning it is the local day's end.
      dateDeadline: !dateDeadline.value ? undefined : planningEnabled.value ? scheduledDeadlineFromDay(dateDeadline.value) : deadlineFromDay(dateDeadline.value),
      description: descriptionText ? plainTextToHtml(descriptionText) : undefined,
      deliverables: deliverables.value,
    }))
    submitted.value = true
    await applyPreset(created.id)
    emit('created', created.id)
  } catch (e) {
    if (e instanceof ApiError && e.status === 403) {
      await refetchProject()
      error.value = t('projects.tools.policyChanged')
      return
    }
    error.value = e instanceof ApiError ? e.message : t('errors.generic')
    errorField.value = e instanceof ApiError ? e.field ?? null : null
    focusError()
  } finally { submitting = false }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <form novalidate data-testid="task-create-form" class="liwan-form" @submit.prevent="submit">
    <UAlert v-if="generalError" role="alert" class="liwan-span-full" color="error" variant="subtle" :title="generalError" />
    <UAlert
      v-if="noProjectsAvailable"
      class="liwan-span-full"
      color="warning"
      variant="subtle"
      icon="i-lucide-folder-kanban"
      data-testid="task-create-no-projects"
      :title="t('tasks.noProjectsTitle')"
      :description="t('tasks.noProjectsHint')"
    >
      <template v-if="canCreateProject" #actions>
        <UButton icon="i-lucide-plus" size="sm" :disabled="!hydrated" to="/projects/new" :label="t('projects.new')" data-testid="task-create-new-project" />
      </template>
    </UAlert>
    <UFormField :label="t('tasks.newTitle')" name="name" required :error="fieldError('name')">
      <UInput id="new-task-name" v-model="name" required class="w-full" :disabled="!hydrated || isPending" />
    </UFormField>
    <UFormField :label="t('tasks.project')" name="project_id" required :error="fieldError('project_id')">
      <p v-if="props.projectId" id="new-task-project" class="text-sm">{{ lockedProjectName }}</p>
      <USelect
        v-else
        id="new-task-project"
        class="w-full"
        :items="(projects ?? []).map((p) => ({ label: p.name, value: String(p.id) }))"
        :model-value="selectedProjectId ? String(selectedProjectId) : undefined"
        :placeholder="t('tasks.project')"
        :disabled="!hydrated || isPending || noProjectsAvailable"
        @update:model-value="selectProject"
      />
    </UFormField>
    <UFormField v-if="planningEnabled && selectedProjectId && canManageDates" :label="t('tasks.drawer.milestone')" name="milestone_id" :required="scheduleRequired" :error="fieldError('milestone_id')">
      <USelect
        id="new-task-milestone"
        class="w-full"
        :items="[{ label: t('tasks.drawer.noMilestone'), value: 'none' }, ...milestoneOptions.map((milestone) => ({ label: milestone.name, value: String(milestone.id) }))]"
        :model-value="selectedMilestoneId ? String(selectedMilestoneId) : 'none'"
        :disabled="!hydrated || isPending"
        @update:model-value="(v) => (selectedMilestoneId = v && v !== 'none' ? Number(v) : undefined)"
      />
    </UFormField>
    <UFormField v-if="planningEnabled && canManageDates" :label="t('tasks.schedule.plannedStart')" name="planned_start" :required="scheduleRequired" :error="fieldError('planned_start')">
      <SharedDateField id="new-task-planned-start" :aria-label="t('tasks.schedule.plannedStart')" v-model="plannedStart" :disabled="!hydrated || isPending" :min-value="planningEnabled ? selectedMilestone?.start_date ?? projectStart ?? undefined : undefined" :max-value="planningEnabled ? selectedMilestone?.deadline ?? projectEnd ?? undefined : undefined" />
    </UFormField>
    <UFormField v-if="canManageDates" :label="t('tasks.drawer.deadline')" name="date_deadline" :required="scheduleRequired" :error="fieldError('date_deadline')">
      <SharedDateField id="new-task-deadline" :aria-label="t('tasks.drawer.deadline')" v-model="dateDeadline" :disabled="!hydrated || isPending" :min-value="planningEnabled ? selectedMilestone?.start_date ?? projectStart ?? undefined : undefined" :max-value="planningEnabled ? selectedMilestone?.deadline ?? projectEnd ?? undefined : undefined" />
    </UFormField>
    <!-- Project quick-create folds the optional fields behind a trigger; every other host shows them. -->
    <UCollapsible
      v-model:open="optionalOpen"
      :data-testid="projectQuick ? 'task-create-optional' : undefined"
      :class="projectQuick ? 'rounded-card border border-default p-4' : undefined"
    >
      <UButton v-if="projectQuick" type="button" color="neutral" variant="ghost" class="w-full justify-between font-semibold" trailing-icon="i-lucide-chevron-down" :ui="{ trailingIcon: 'transition-transform group-data-[state=open]:rotate-180' }">{{ t('tasks.quick.optional') }}</UButton>
      <template #content>
        <div class="grid gap-(--liwan-gap-card)" :class="projectQuick && 'pt-4'">
          <UFormField :label="t('tasks.drawer.description')" name="description" class="liwan-span-full">
            <UTextarea id="new-task-description" v-model="description" class="w-full" :rows="4" :placeholder="t('tasks.descriptionField.placeholder')" :disabled="!hydrated || isPending" />
          </UFormField>
          <UFormField :label="t('tasks.deliverables.title')" :description="t('tasks.deliverables.hint')" name="deliverables" class="liwan-span-full">
            <div class="grid gap-2">
              <div v-if="deliverables.length" class="space-y-2">
                <div v-for="(item, index) in deliverables" :key="index" class="flex items-center gap-2">
                  <UInput v-model="item.name" class="flex-1" :aria-label="t('tasks.deliverables.name')" :disabled="!hydrated || isPending" />
                  <UButton type="button" color="neutral" variant="ghost" size="sm" square icon="i-lucide-x" :disabled="!hydrated || isPending" :aria-label="t('tasks.deliverables.remove')" @click="removeDeliverable(index)" />
                </div>
              </div>
              <p v-else class="text-sm text-muted">{{ t('tasks.deliverables.empty') }}</p>
              <div>
                <UButton type="button" color="neutral" variant="outline" size="sm" icon="i-lucide-plus" :disabled="!hydrated || isPending" @click="addDeliverable">{{ t('tasks.deliverables.add') }}</UButton>
              </div>
            </div>
          </UFormField>
        </div>
      </template>
    </UCollapsible>
    <SharedFormActions class="flex flex-wrap gap-2 justify-end liwan-span-full">
      <UButton color="neutral" variant="outline" type="button" :disabled="!hydrated || isPending" @click="emit('cancel')">{{ t('app.cancel') }}</UButton>
      <UButton type="submit" icon="i-lucide-plus" :loading="isPending" :disabled="!hydrated || isPending">{{ t('app.create') }}</UButton>
    </SharedFormActions>
  </form>
</template>
