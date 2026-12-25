<script setup lang="ts">
import type { HelpdeskTeamResource, RequestType, RequestTypeUpdate } from '@liwan/contracts'
import { useUpdateHelpdeskRequestType } from '@/composables/helpdesk/useHelpdeskIntake'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'
import { saveErrorMessage } from '@/utils/formFeedback'

// Form for one request type: the team its tickets go to (none means the intake's or the settings' team) and the next step
// the sender shows, in Arabic and in English.
const props = defineProps<{ requestType: RequestType; teams: readonly Pick<HelpdeskTeamResource, 'id' | 'name'>[] }>()
const emit = defineEmits<{ done: []; cancel: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const save = useUpdateHelpdeskRequestType()

const NONE = 'none'
const NEXT_STEP_MAX = 500
const teamId = ref(props.requestType.team ? String(props.requestType.team.id) : NONE)
const nextStepAr = ref(props.requestType.next_step_ar)
const nextStepEn = ref(props.requestType.next_step_en)
const baseline = { teamId: teamId.value, nextStepAr: nextStepAr.value, nextStepEn: nextStepEn.value }
const attempted = ref(false)
const submitted = ref(false)
const failure = ref<unknown>(null)

const teamItems = computed(() => [{ value: NONE, label: t('helpdesk.settings.requestTypes.noTeam') }, ...props.teams.map(team => ({ value: String(team.id), label: team.name }))])
const nextStepError = (value: string) => attempted.value && !value.trim() ? t('helpdesk.settings.requestTypes.nextStepRequired') : undefined
const valid = computed(() => nextStepAr.value.trim() !== '' && nextStepEn.value.trim() !== '')
const dirty = computed(() => !submitted.value && (
  teamId.value !== baseline.teamId || nextStepAr.value !== baseline.nextStepAr || nextStepEn.value !== baseline.nextStepEn
))
const disabled = computed(() => !hydrated.value || save.isPending.value)
// Naming the first team stays part of the setup; changing it routes the new tickets to other people.
const teamLocked = computed(() => supportLocked.value && Boolean(props.requestType.team))

// Only what differs from the loaded request type is sent: a team-only change must not write the default texts as overrides.
function changes(): RequestTypeUpdate {
  const body: RequestTypeUpdate = {}
  if (teamId.value !== baseline.teamId) body.team_id = teamId.value === NONE ? null : Number(teamId.value)
  if (nextStepAr.value.trim() !== baseline.nextStepAr) body.next_step_ar = nextStepAr.value.trim()
  if (nextStepEn.value.trim() !== baseline.nextStepEn) body.next_step_en = nextStepEn.value.trim()
  return body
}

async function submit() {
  attempted.value = true
  if (disabled.value || !valid.value) return
  failure.value = null
  const body = changes()
  try {
    if (Object.keys(body).length) await save.mutateAsync({ code: props.requestType.code, body })
    submitted.value = true
    emit('done')
  } catch (cause) {
    failure.value = cause
  }
}
</script>

<template>
  <UForm :state="{ nextStepAr, nextStepEn }" class="liwan-form" method="post" :loading-auto="false" novalidate data-testid="helpdesk-request-type-form" @submit="submit">
    <SharedUnsavedChanges :dirty="dirty" />
    <UAlert
      v-if="failure"
      role="alert"
      color="error"
      variant="subtle"
      :title="t('app.saveFailed')"
      :description="saveErrorMessage(failure, t('helpdesk.settings.requestTypes.failed'), t('errors.saveUncertain'))"
      data-testid="helpdesk-request-type-error"
    />
    <div class="liwan-auto-grid">
      <UFormField :label="t('helpdesk.settings.requestTypes.team')" name="helpdesk-request-type-team" :help="(teamLocked && supportReason) || t('helpdesk.settings.requestTypes.teamHint')" class="liwan-span-full">
        <USelect id="helpdesk-request-type-team" v-model="teamId" :items="teamItems" class="w-full" :disabled="disabled || teamLocked" data-testid="helpdesk-request-type-team" />
      </UFormField>
      <UFormField :label="t('helpdesk.settings.requestTypes.nextStepAr')" name="helpdesk-request-type-ar" required :help="t('helpdesk.settings.requestTypes.nextStepHint')" :error="nextStepError(nextStepAr)">
        <UTextarea id="helpdesk-request-type-ar" v-model="nextStepAr" :rows="3" :maxlength="NEXT_STEP_MAX" class="w-full" :disabled="disabled" data-testid="helpdesk-request-type-ar" />
      </UFormField>
      <UFormField :label="t('helpdesk.settings.requestTypes.nextStepEn')" name="helpdesk-request-type-en" required :error="nextStepError(nextStepEn)">
        <UTextarea id="helpdesk-request-type-en" v-model="nextStepEn" dir="ltr" :rows="3" :maxlength="NEXT_STEP_MAX" class="w-full" :disabled="disabled" data-testid="helpdesk-request-type-en" />
      </UFormField>
    </div>
    <SharedFormActions>
      <div class="ms-auto flex items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :disabled="save.isPending.value" :label="t('app.cancel')" @click="emit('cancel')" />
        <UButton type="submit" :disabled="disabled" :loading="save.isPending.value" :label="t('app.saveChanges')" data-testid="helpdesk-request-type-save" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
