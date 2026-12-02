<script setup lang="ts">
import type { CrmOpportunity, CrmOpportunityCreate, CrmSource, CrmStage } from '@liwan/contracts'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { crmErrorMessage } from '@/utils/crmErrors'

// The create form of the route-backed panel. The agent is left out of the body unless the user may assign:
// then an agent, or the shared pool (null), can be chosen; otherwise the creator takes the record.
const props = defineProps<{
  sources: CrmSource[]
  stages?: CrmStage[]
  presetStageId?: number
  canSetStage?: boolean
  canAssign: boolean
  save: (body: CrmOpportunityCreate, stageId?: number) => Promise<CrmOpportunity>
  cancelTo: string
}>()
const emit = defineEmits<{ saved: [opportunity: CrmOpportunity] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const formEl = ref<HTMLElement | null>(null)
const contactName = ref('')
const phone = ref('')
const email = ref('')
const sourceId = ref<number | undefined>()
const stageId = ref<number | undefined>(props.presetStageId)
const stageTouched = ref(false)
const agentId = ref<number | null>(null)
const pool = ref(false)
const attempted = ref(false)
const pending = ref(false)
const saved = ref(false)
const failure = ref<unknown>(null)

watch(() => props.presetStageId, (value) => {
  if (!stageTouched.value) stageId.value = value
})

function pickStage(value: unknown) {
  stageTouched.value = true
  stageId.value = typeof value === 'number' ? value : undefined
}

const dirty = computed(() => Boolean(contactName.value || phone.value || email.value || sourceId.value || agentId.value || pool.value || (stageTouched.value && stageId.value !== props.presetStageId)))
const contactError = computed(() => (attempted.value && !contactName.value.trim() ? t('crm.opportunities.form.contactRequired') : undefined))
const phoneError = computed(() => {
  if (attempted.value && !phone.value.trim()) return t('crm.opportunities.form.phoneRequired')
  const error = failure.value as { status?: number; field?: string } | null
  return error?.status === 422 && error.field === 'phone' ? crmErrorMessage(error, t) : undefined
})
const validationErrors = computed<ErrorSummaryItem[]>(() => {
  const list: ErrorSummaryItem[] = []
  if (contactError.value) list.push({ field: 'contact-name', message: contactError.value })
  if (phoneError.value) list.push({ field: 'contact-phone', message: phoneError.value })
  return list
})
const formError = computed(() => (failure.value && !phoneError.value ? crmErrorMessage(failure.value, t) : ''))

async function submit() {
  attempted.value = true
  failure.value = null
  if (pending.value) return
  if (validationErrors.value.length) {
    if (formEl.value) focusFormField(formEl.value, validationErrors.value[0]!.field)
    return
  }
  const body: CrmOpportunityCreate = { contact_name: contactName.value.trim(), phone: phone.value.trim() }
  if (email.value.trim()) body.email = email.value.trim()
  if (sourceId.value) body.source_id = sourceId.value
  if (props.canAssign && pool.value) body.user_id = null
  else if (props.canAssign && agentId.value) body.user_id = agentId.value
  pending.value = true
  try {
    const created = await props.save(body, props.canSetStage ? stageId.value : undefined)
    saved.value = true
    emit('saved', created)
  } catch (error) {
    failure.value = error
  } finally {
    pending.value = false
  }
}
</script>

<template>
  <div ref="formEl">
    <UForm novalidate :state="{}" class="liwan-form" data-testid="crm-opportunity-form" @submit="submit">
      <SharedUnsavedChanges :dirty="dirty && !pending && !saved" />
      <SharedErrorSummary :title="t('crm.opportunities.form.errorSummary')" :errors="validationErrors" />
      <SharedFormSection>
        <UFormField :label="t('crm.opportunities.form.contact')" name="contact-name" data-field="contact-name" required :error="contactError">
          <UInput id="contact-name" v-model="contactName" class="w-full" :maxlength="200" :disabled="!hydrated || pending" />
        </UFormField>
        <UFormField :label="t('crm.opportunities.form.phone')" name="contact-phone" data-field="contact-phone" required :error="phoneError">
          <UInput id="contact-phone" v-model="phone" type="tel" dir="ltr" class="w-full tabular-nums" :maxlength="200" :disabled="!hydrated || pending" />
        </UFormField>
        <UFormField :label="t('crm.opportunities.form.email')" name="contact-email">
          <UInput id="contact-email" v-model="email" type="email" dir="ltr" class="w-full" :maxlength="254" :disabled="!hydrated || pending" />
        </UFormField>
        <UFormField v-if="canSetStage && stages?.length" :label="t('crm.opportunities.form.stage')" name="contact-stage">
          <USelect id="contact-stage" :model-value="stageId" class="w-full" :items="stages.map(stage => ({ value: stage.id, label: stage.name }))" :placeholder="t('crm.opportunities.form.stageDefault')" :disabled="!hydrated || pending" data-testid="crm-opportunity-stage" @update:model-value="pickStage" />
        </UFormField>
        <UFormField :label="t('crm.opportunities.form.source')" name="contact-source">
          <USelect id="contact-source" v-model="sourceId" class="w-full" :items="sources.map(source => ({ value: source.id, label: source.name }))" :placeholder="t('crm.opportunities.form.sourceNone')" :disabled="!hydrated || pending" />
        </UFormField>
        <template v-if="canAssign">
          <UFormField :label="t('crm.opportunities.form.agent')" name="contact-agent" :help="t('crm.opportunities.form.agentHint')">
            <SharedPersonPicker id="contact-agent" v-model="agentId" value-key="user_id" endpoint="/api/v1/crm/agents" :disabled="!hydrated || pending || pool" />
          </UFormField>
          <USwitch v-model="pool" :label="t('crm.opportunities.form.pool')" :disabled="!hydrated || pending" />
        </template>
        <UAlert v-if="formError" role="alert" color="error" variant="subtle" :description="formError" />
      </SharedFormSection>
      <SharedFormActions>
        <UButton type="button" color="neutral" variant="outline" :to="cancelTo" :label="t('app.cancel')" />
        <UButton type="submit" class="ms-auto" icon="i-lucide-plus" :loading="pending" :disabled="!hydrated || pending" :label="t('crm.opportunities.form.submit')" data-testid="crm-opportunity-save" />
      </SharedFormActions>
    </UForm>
  </div>
</template>
