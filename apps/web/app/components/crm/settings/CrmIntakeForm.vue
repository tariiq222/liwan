<script setup lang="ts">
import type { CrmIntake, CrmIntakeDedup, CrmIntakeMode, CrmIntakeSubmissionPurpose } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useCreateCrmIntake, usePatchCrmIntake } from '@/composables/crm/useCrmIntakes'
import { useCrmSources } from '@/composables/crm/useCrmLists'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'
import { CRM_INTAKE_TURNSTILE_CONNECT, crmIntakeCreateBody, crmIntakeDraftOf, crmIntakePatchBody } from '@/utils/crmIntake'
import { saveErrorMessage } from '@/utils/formFeedback'

// The form of the create panel and of the intake's edit page: a name, the way leads arrive (fixed once created), the
// source every lead of the intake carries, the owner they go to, how a repeat visitor is matched, and the limits. The same
// rules as the server run first (the contract's schema); a server 422 names its field and shows beside it. Editing
// sends only what changed with the revision it was made from; a 409 means someone saved first and the page reloads.
const props = defineProps<{ intake?: CrmIntake }>()
const emit = defineEmits<{ done: [intake: CrmIntake]; cancel: []; reload: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const toast = useToast()
const create = useCreateCrmIntake()
const patch = usePatchCrmIntake()
const sources = useCrmSources()
const idBase = useId()

const base = ref<CrmIntake | undefined>(props.intake)
const draft = reactive(crmIntakeDraftOf(props.intake))
const fieldErrors = ref<Record<string, string>>({})
const failure = ref('')
const conflict = ref(false)
const submitted = ref(false)

const editing = computed(() => base.value !== undefined)
const webForm = computed(() => draft.mode === 'web_form')
const busy = computed(() => !hydrated.value || create.isPending.value || patch.isPending.value)
// Naming the first owner stays part of the setup; changing them gives the new leads to somebody else.
const ownerLocked = computed(() => supportLocked.value && Boolean(base.value?.user_id))
const sourceItems = computed(() => {
  const rows = (sources.data.value?.items ?? []).filter(source => source.active || source.id === base.value?.source_id)
  return rows.map(source => ({ label: source.name, value: source.id }))
})
const modeItems = computed(() => (['server', 'web_form'] as CrmIntakeMode[]).map(value => ({ value, label: t(`crm.settings.intakes.mode.${value}`), description: t(`crm.settings.intakes.modeHint.${value}`), disabled: value === 'web_form' && draft.submissionPurpose !== 'any' })))
const purposeItems = computed(() => (['any', 'registration', 'quote'] as CrmIntakeSubmissionPurpose[]).map(value => ({ value, label: t(`crm.settings.intakes.purpose.${value}`) })))
const purposeRestricted = computed(() => draft.submissionPurpose !== 'any')
const dedupItems = computed(() => (['email_or_phone', 'email', 'phone'] as CrmIntakeDedup[]).map(value => ({ value, label: t(`crm.settings.intakes.dedup.${value}`) })))
const turnstileMissing = computed(() => webForm.value && base.value !== undefined && !base.value.human_check_available)
const knownOwner = computed(() => (base.value?.user_id && base.value.user_name ? [{ id: base.value.user_id, name: base.value.user_name }] : []))
const changed = computed(() => {
  const current = base.value
  if (!current) return Boolean(draft.name.trim())
  const checked = crmIntakePatchBody(current, draft)
  return 'errors' in checked || checked.body !== null
})
const dirty = computed(() => !submitted.value && changed.value)

const fieldId = (field: string) => `${idBase}-${field}`
const errorText = (key: string) => t(`crm.settings.intakes.errors.${key}`)

function resetTo(intake: CrmIntake) {
  base.value = intake
  Object.assign(draft, crmIntakeDraftOf(intake))
}
// A reload after a conflict brings the newer intake: the draft starts over from it.
watch(() => props.intake, (intake) => {
  if (!intake || intake.revision === base.value?.revision) return
  resetTo(intake)
  conflict.value = false
  failure.value = ''
})

async function focusField(field: string) {
  await nextTick()
  document.getElementById(fieldId(field))?.focus()
}

// What a submit sends: the problems found first, nothing when an edit changed nothing, else the request itself.
function prepare(): { errors: Record<string, string> } | { send: () => Promise<CrmIntake> } | null {
  const current = base.value
  if (!current) {
    const checked = crmIntakeCreateBody(draft)
    return 'errors' in checked ? checked : { send: () => create.mutateAsync(checked.body) }
  }
  const checked = crmIntakePatchBody(current, draft)
  if ('errors' in checked) return checked
  const { body } = checked
  return body === null ? null : { send: () => patch.mutateAsync({ id: current.id, body }) }
}

async function submit() {
  if (busy.value) return
  failure.value = ''
  fieldErrors.value = {}
  conflict.value = false
  const request = prepare()
  if (!request) return
  if ('errors' in request) {
    fieldErrors.value = Object.fromEntries(Object.entries(request.errors).map(([field, key]) => [field, errorText(key)]))
    await focusField(Object.keys(request.errors)[0] ?? 'name')
    return
  }
  try {
    const saved = await request.send()
    if (editing.value) {
      resetTo(saved)
      toast.add({ title: t('crm.settings.intakes.saved'), color: 'success' })
    } else submitted.value = true
    emit('done', saved)
  } catch (error) {
    if (error instanceof ApiError && error.status === 409) {
      conflict.value = true
      return
    }
    const field = error instanceof ApiError && error.status === 422 ? error.field : undefined
    const text = saveErrorMessage(error, t('errors.generic'), t('errors.saveUncertain'))
    if (field && ['name', 'source_id', 'user_id', 'rate_limit_per_minute', 'per_client_limit_per_minute', 'human_check', 'submission_purpose', 'allow_sales_requests'].includes(field)) {
      fieldErrors.value = { [field]: text }
      await focusField(field)
    } else failure.value = text
  }
}
</script>

<template>
  <UForm :state="{ name: draft.name }" class="liwan-form" method="post" :loading-auto="false" novalidate data-testid="crm-intake-form" @submit="submit">
    <SharedUnsavedChanges :dirty="dirty" />
    <UAlert v-if="conflict" role="alert" color="warning" variant="subtle" :title="t('crm.settings.intakes.conflict')" data-testid="crm-intake-conflict">
      <template #actions>
        <UButton color="neutral" variant="outline" :label="t('crm.settings.intakes.reload')" data-testid="crm-intake-reload" @click="emit('reload')" />
      </template>
    </UAlert>
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="t('app.saveFailed')" :description="failure" data-testid="crm-intake-error" />
    <SharedFormSection panel :title="t('crm.settings.intakes.form.details')">
      <div class="grid gap-4">
        <UFormField :label="t('crm.settings.intakes.form.name')" :description="t('crm.settings.intakes.form.nameHint')" name="name" required :error="fieldErrors.name">
          <UInput :id="fieldId('name')" v-model="draft.name" class="w-full" :maxlength="200" required :disabled="busy" data-testid="crm-intake-name" />
        </UFormField>
        <UFormField :label="t('crm.settings.intakes.form.mode')" name="mode">
          <URadioGroup v-if="!editing" v-model="draft.mode" :items="modeItems" :disabled="busy" data-testid="crm-intake-mode" />
          <p v-else class="text-sm text-highlighted" data-testid="crm-intake-mode-fixed">{{ t(`crm.settings.intakes.mode.${draft.mode}`) }} · {{ t('crm.settings.intakes.form.modeFixed') }}</p>
        </UFormField>
        <SharedSettingRow v-if="editing" :label="t('crm.settings.intakes.form.active')" :description="t('crm.settings.intakes.form.activeHint')">
          <USwitch v-model="draft.active" :aria-label="t('crm.settings.intakes.form.active')" :disabled="busy" data-testid="crm-intake-active" />
        </SharedSettingRow>
      </div>
    </SharedFormSection>
    <SharedFormSection panel :title="t('crm.settings.intakes.form.routing')" :description="t('crm.settings.intakes.form.routingHint')">
      <div class="grid gap-4">
        <UFormField :label="t('crm.settings.intakes.form.source')" :description="t('crm.settings.intakes.form.sourceHint')" name="source_id" required :error="fieldErrors.source_id">
          <USelect :id="fieldId('source_id')" :model-value="draft.sourceId ?? undefined" :items="sourceItems" :loading="sources.isLoading.value" :placeholder="t('crm.settings.intakes.form.chooseSource')" class="w-full" :disabled="busy" data-testid="crm-intake-source" @update:model-value="value => { draft.sourceId = typeof value === 'number' ? value : null }" />
        </UFormField>
        <UFormField :label="t('crm.settings.intakes.form.owner')" :description="(ownerLocked && supportReason) || t('crm.settings.intakes.form.ownerHint')" name="user_id" :error="fieldErrors.user_id">
          <SharedPersonPicker :id="fieldId('user_id')" :model-value="draft.userId" value-key="user_id" endpoint="/api/v1/crm/agents" :known="knownOwner" :disabled="busy || ownerLocked" :aria-label="t('crm.settings.intakes.form.owner')" @update:model-value="value => { draft.userId = typeof value === 'number' ? value : null }" />
        </UFormField>
        <SharedSettingRow v-if="base?.team_name || base?.tags.length" :label="t('crm.settings.intakes.form.assigned')">
          <span class="text-sm text-highlighted" data-testid="crm-intake-assigned">{{ [base?.team_name, ...(base?.tags.map(tag => tag.name) ?? [])].filter(Boolean).join(t('crm.settings.intakes.separator')) }}</span>
        </SharedSettingRow>
      </div>
    </SharedFormSection>
    <SharedFormSection panel :title="t('crm.settings.intakes.form.screening')" :description="t('crm.settings.intakes.form.screeningHint')">
      <div class="grid gap-4">
        <UFormField :label="t('crm.settings.intakes.form.dedup')" :description="t('crm.settings.intakes.form.dedupHint')" name="dedup">
          <URadioGroup v-model="draft.dedup" :items="dedupItems" :disabled="busy" data-testid="crm-intake-dedup" />
        </UFormField>
        <SharedSettingRow v-if="!webForm" :label="t('crm.settings.intakes.form.allowSalesRequests')" :description="t(purposeRestricted ? 'crm.settings.intakes.form.salesRequestsLocked' : 'crm.settings.intakes.form.allowSalesRequestsHint')">
          <USwitch :id="fieldId('allow_sales_requests')" v-model="draft.allowSalesRequests" :aria-label="t('crm.settings.intakes.form.allowSalesRequests')" :disabled="busy || purposeRestricted" data-testid="crm-intake-sales-requests" />
        </SharedSettingRow>
        <p v-if="fieldErrors.allow_sales_requests" role="alert" class="text-sm text-error">{{ fieldErrors.allow_sales_requests }}</p>
        <UFormField :label="t('crm.settings.intakes.form.submissionPurpose')" :description="t(!webForm && draft.allowSalesRequests ? 'crm.settings.intakes.form.submissionPurposeHint' : 'crm.settings.intakes.form.submissionPurposeUnavailable')" name="submission_purpose" :error="fieldErrors.submission_purpose">
          <URadioGroup :id="fieldId('submission_purpose')" v-model="draft.submissionPurpose" :items="purposeItems" :disabled="busy || webForm || !draft.allowSalesRequests" data-testid="crm-intake-purpose" />
        </UFormField>
        <SharedSettingRow :label="t('crm.settings.intakes.form.businessEmail')" :description="t('crm.settings.intakes.form.businessEmailHint')">
          <USwitch v-model="draft.businessEmailOnly" :aria-label="t('crm.settings.intakes.form.businessEmail')" :disabled="busy" data-testid="crm-intake-business-email" />
        </SharedSettingRow>
        <div v-if="webForm" class="grid gap-2" data-testid="crm-intake-human-check">
          <p class="text-sm font-medium text-highlighted">{{ t('crm.settings.intakes.form.humanCheck') }}</p>
          <p class="text-sm text-muted">{{ t('crm.settings.intakes.form.humanCheckHint') }}</p>
          <UAlert v-if="turnstileMissing" role="status" color="warning" variant="subtle" icon="i-lucide-shield-alert" :title="t('crm.settings.intakes.form.turnstileMissing')" :description="t('crm.settings.intakes.form.turnstileMissingHint')" data-testid="crm-intake-turnstile-missing">
            <template #actions>
              <UButton :to="CRM_INTAKE_TURNSTILE_CONNECT" color="neutral" variant="outline" icon="i-lucide-plug-zap" :label="t('crm.settings.intakes.form.connectTurnstile')" />
            </template>
          </UAlert>
          <p v-else-if="editing" class="text-sm text-highlighted" data-testid="crm-intake-turnstile-ready">{{ t('crm.settings.intakes.form.turnstileReady') }}</p>
          <p v-else class="text-sm text-muted">
            {{ t('crm.settings.intakes.form.turnstileNeeded') }}
            <NuxtLink :to="CRM_INTAKE_TURNSTILE_CONNECT" class="text-primary hover:underline">{{ t('crm.settings.intakes.form.connectTurnstile') }}</NuxtLink>
          </p>
          <p v-if="fieldErrors.human_check" class="text-sm text-error" role="alert">{{ fieldErrors.human_check }}</p>
        </div>
      </div>
    </SharedFormSection>
    <SharedFormSection panel :title="t('crm.settings.intakes.form.limits')">
      <div class="liwan-auto-grid">
        <UFormField :label="t('crm.settings.intakes.form.rateLimit')" :description="t('crm.settings.intakes.form.rateLimitHint')" name="rate_limit_per_minute" :error="fieldErrors.rate_limit_per_minute">
          <UInput :id="fieldId('rate_limit_per_minute')" v-model="draft.rateLimit" type="number" inputmode="numeric" min="1" max="600" dir="ltr" class="w-full" :disabled="busy" data-testid="crm-intake-rate" />
        </UFormField>
        <UFormField v-if="webForm" :label="t('crm.settings.intakes.form.perClientLimit')" :description="t('crm.settings.intakes.form.perClientLimitHint')" name="per_client_limit_per_minute" :error="fieldErrors.per_client_limit_per_minute">
          <UInput :id="fieldId('per_client_limit_per_minute')" v-model="draft.perClientLimit" type="number" inputmode="numeric" min="1" max="60" dir="ltr" class="w-full" :disabled="busy" data-testid="crm-intake-per-client" />
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormActions>
      <div class="ms-auto flex items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :disabled="create.isPending.value || patch.isPending.value" :label="t('app.cancel')" @click="emit('cancel')" />
        <UButton type="submit" :disabled="busy" :loading="create.isPending.value || patch.isPending.value" :label="editing ? t('app.saveChanges') : t('app.create')" data-testid="crm-intake-save" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
