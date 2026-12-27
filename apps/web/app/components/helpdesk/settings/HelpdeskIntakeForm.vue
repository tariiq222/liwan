<script setup lang="ts">
import type { HelpdeskCategoryResource, HelpdeskTeamResource, Intake, IntakePriority } from '@liwan/contracts'
import { useCreateHelpdeskIntake, useUpdateHelpdeskIntake } from '@/composables/helpdesk/useHelpdeskIntake'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'
import { saveErrorMessage } from '@/utils/formFeedback'
import { HELPDESK_INTAKE_PRIORITY } from '../helpdeskStatus'

// Form for creating an intake or editing one: its name, whether it is on, and where its tickets land. A choice left empty
// falls back to the support settings (default team, default priority).
const props = defineProps<{
  intake?: Intake
  teams: readonly Pick<HelpdeskTeamResource, 'id' | 'name'>[]
  categories: readonly Pick<HelpdeskCategoryResource, 'id' | 'complete_name'>[]
}>()
const emit = defineEmits<{ done: []; cancel: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const create = useCreateHelpdeskIntake()
const update = useUpdateHelpdeskIntake()

// "No choice" is a string: a numeric 0 is read as an empty value, so the server and the browser would render it differently.
const NONE = 'none'
const name = ref(props.intake?.name ?? '')
const enabled = ref(props.intake?.enabled ?? true)
const teamId = ref(props.intake?.team ? String(props.intake.team.id) : NONE)
const categoryId = ref(props.intake?.category ? String(props.intake.category.id) : NONE)
const priority = ref<IntakePriority | typeof NONE>(props.intake?.priority ?? NONE)
const baseline = { name: name.value, enabled: enabled.value, teamId: teamId.value, categoryId: categoryId.value, priority: priority.value }
const attempted = ref(false)
const submitted = ref(false)
const failure = ref<unknown>(null)

const teamItems = computed(() => [{ value: NONE, label: t('helpdesk.settings.intakes.fromSettings') }, ...props.teams.map(team => ({ value: String(team.id), label: team.name }))])
const categoryItems = computed(() => [{ value: NONE, label: t('helpdesk.form.none') }, ...props.categories.map(row => ({ value: String(row.id), label: row.complete_name }))])
const priorityItems = computed(() => [
  { value: NONE, label: t('helpdesk.settings.intakes.fromSettings') },
  ...(Object.entries(HELPDESK_INTAKE_PRIORITY) as [IntakePriority, string][]).map(([value, level]) => ({ value, label: t(`helpdesk.priority.${level}`) })),
])
const pending = computed(() => create.isPending.value || update.isPending.value)
const nameError = computed(() => !name.value.trim() ? t('helpdesk.settings.resources.nameRequired') : undefined)
const valid = computed(() => name.value.trim() !== '')
const dirty = computed(() => !submitted.value && (
  name.value !== baseline.name || enabled.value !== baseline.enabled || teamId.value !== baseline.teamId
  || categoryId.value !== baseline.categoryId || priority.value !== baseline.priority
))
const disabled = computed(() => !hydrated.value || pending.value)
// Naming the first team stays part of the setup; changing it routes the new tickets to other people.
const teamLocked = computed(() => supportLocked.value && Boolean(props.intake?.team))

async function submit() {
  attempted.value = true
  if (disabled.value || !valid.value) return
  failure.value = null
  const body = {
    name: name.value.trim(),
    enabled: enabled.value,
    ...(teamLocked.value ? {} : { team_id: teamId.value === NONE ? null : Number(teamId.value) }),
    category_id: categoryId.value === NONE ? null : Number(categoryId.value),
    priority: priority.value === NONE ? null : priority.value,
  }
  try {
    if (props.intake) await update.mutateAsync({ id: props.intake.id, body })
    else await create.mutateAsync(body)
    submitted.value = true
    emit('done')
  } catch (cause) {
    failure.value = cause
  }
}
</script>

<template>
  <UForm :state="{ name }" class="liwan-form" method="post" :loading-auto="false" novalidate data-testid="helpdesk-intake-form" @submit="submit">
    <SharedUnsavedChanges :dirty="dirty" />
    <UAlert
      v-if="failure"
      role="alert"
      color="error"
      variant="subtle"
      :title="t('app.saveFailed')"
      :description="saveErrorMessage(failure, t('helpdesk.settings.intakes.failed'), t('errors.saveUncertain'))"
      data-testid="helpdesk-intake-error"
    />
    <div class="liwan-auto-grid">
      <UFormField :label="t('helpdesk.settings.resources.name')" name="helpdesk-intake-name" required :help="t('helpdesk.settings.intakes.nameHint')" :error="attempted ? nameError : undefined">
        <UInput id="helpdesk-intake-name" v-model="name" class="w-full" :maxlength="120" :disabled="disabled" required data-testid="helpdesk-intake-name" />
      </UFormField>
      <UFormField :label="t('helpdesk.settings.intakes.team')" name="helpdesk-intake-team" :help="(teamLocked && supportReason) || t('helpdesk.settings.intakes.teamHint')">
        <USelect id="helpdesk-intake-team" v-model="teamId" :items="teamItems" class="w-full" :disabled="disabled || teamLocked" data-testid="helpdesk-intake-team" />
      </UFormField>
      <UFormField :label="t('helpdesk.settings.intakes.category')" name="helpdesk-intake-category">
        <USelect id="helpdesk-intake-category" v-model="categoryId" :items="categoryItems" class="w-full" :disabled="disabled" data-testid="helpdesk-intake-category" />
      </UFormField>
      <UFormField :label="t('helpdesk.columns.priority')" name="helpdesk-intake-priority">
        <USelect id="helpdesk-intake-priority" v-model="priority" :items="priorityItems" class="w-full" :disabled="disabled" data-testid="helpdesk-intake-priority" />
      </UFormField>
      <div class="liwan-span-full">
        <SharedSettingRow :label="t('helpdesk.settings.intakes.enabled')" :description="t('helpdesk.settings.intakes.enabledHint')">
          <USwitch v-model="enabled" :aria-label="t('helpdesk.settings.intakes.enabled')" :disabled="disabled" data-testid="helpdesk-intake-enabled" />
        </SharedSettingRow>
      </div>
    </div>
    <SharedFormActions>
      <div class="ms-auto flex items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :disabled="pending" :label="t('app.cancel')" @click="emit('cancel')" />
        <UButton type="submit" :disabled="disabled" :loading="pending" :label="intake ? t('app.saveChanges') : t('app.create')" data-testid="helpdesk-intake-save" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
