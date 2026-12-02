<script setup lang="ts">
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { ApiError } from '@/composables/useApi'
import { owningListBack } from '@/utils/recordListOrigin'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()

const sourcePaths = useRecordListPaths(['/hr/recruitment'])
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))
const canManage = computed(() => can('hr.recruitment.manage'))
const jobs = useHrRecruitmentJobList(computed(() => ({ active: 'true' as const, limit: 100 })))
const { mutateAsync: createApplicant, isPending } = useCreateHrApplicant()

const partnerName = ref('')
const jobId = ref<number | null>(null)
const emailFrom = ref('')
const partnerPhone = ref('')
const availability = ref<string | null>(null)
const attempted = ref(false)
const saved = ref(false)
const error = ref('')
const serverField = ref('')

const jobOptions = computed(() => (jobs.data.value?.items ?? []).map(job => ({ value: String(job.id), label: job.name })))
const dirty = computed(() => !saved.value && Boolean(partnerName.value || jobId.value || emailFrom.value || partnerPhone.value || availability.value))

function fieldError(field: string) {
  return serverField.value === field ? error.value : undefined
}
const nameError = computed(() => attempted.value && !partnerName.value.trim() ? t('hrRecruitment.form.nameRequired') : fieldError('partner_name'))
const jobError = computed(() => attempted.value && !jobId.value ? t('hrRecruitment.form.jobRequired') : fieldError('job_id'))
const emailError = computed(() => fieldError('email_from'))
const summaryErrors = computed<ErrorSummaryItem[]>(() => {
  if (!attempted.value) return []
  const list: ErrorSummaryItem[] = []
  if (nameError.value) list.push({ field: 'partner_name', message: nameError.value })
  if (jobError.value) list.push({ field: 'job_id', message: jobError.value })
  if (emailError.value) list.push({ field: 'email_from', message: emailError.value })
  return list
})

async function focusFirstInvalid(field?: string) {
  await nextTick()
  if (typeof document === 'undefined') return
  const target = field || summaryErrors.value[0]?.field
  if (target) focusFormField(document, target)
}

async function submit() {
  if (!hydrated.value || isPending.value) return
  attempted.value = true
  error.value = ''
  serverField.value = ''
  if (!partnerName.value.trim() || !jobId.value) {
    await focusFirstInvalid()
    return
  }
  try {
    const applicant = await createApplicant({
      partner_name: partnerName.value.trim(),
      job_id: jobId.value,
      email_from: emailFrom.value.trim() || undefined,
      partner_phone: partnerPhone.value.trim() || undefined,
      availability: availability.value ?? undefined,
    })
    saved.value = true
    await nextTick()
    await navigateTo({ path: `/hr/recruitment/${applicant.id}`, query: { returnTo: router.resolve(backTo.value).fullPath } }, { replace: true })
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : t('errors.generic')
    serverField.value = cause instanceof ApiError ? cause.field ?? '' : ''
    if (serverField.value) await focusFirstInvalid(serverField.value)
  }
}
</script>

<template>
  <SharedCreatePanel :title="t('hrRecruitment.newApplicant')" :back-to="backTo">
    <SharedUnsavedChanges :dirty="dirty" />
    <SharedForbiddenState v-if="!canManage" />
    <SharedPageState empty-icon="i-lucide-briefcase" v-else :loading="jobs.isLoading.value" :error="jobs.error.value" :empty="!jobs.isLoading.value && !jobOptions.length" :empty-text="t('hrRecruitment.form.noJobs')" @retry="jobs.refetch">
      <UForm novalidate :state="{ partnerName, jobId, emailFrom, partnerPhone, availability }" class="liwan-form" method="post" data-testid="hr-recruitment-applicant-form" @submit="submit">
        <UAlert v-if="error && !serverField" role="alert" color="error" variant="subtle" :title="error" />
        <SharedErrorSummary v-if="summaryErrors.length > 1" :title="t('hr.form.errorSummary')" :errors="summaryErrors" />
        <SharedFormSection panel :title="t('hrRecruitment.form.details')">
          <div class="grid gap-4">
            <UFormField :label="t('hrRecruitment.form.name')" name="hr-recruitment-name" data-field="partner_name" required :error="nameError">
              <UInput
                id="hr-recruitment-name"
                v-model="partnerName"
                class="w-full"
                :placeholder="t('hrRecruitment.form.namePlaceholder')"
                :disabled="!hydrated || isPending"
                data-testid="hr-recruitment-name"
              />
            </UFormField>
            <UFormField :label="t('hrRecruitment.form.job')" name="hr-recruitment-job" data-field="job_id" required :error="jobError">
              <USelect
                id="hr-recruitment-job"
                class="w-full"
                :model-value="jobId ? String(jobId) : undefined"
                :items="jobOptions"
                :placeholder="t('hrRecruitment.form.chooseJob')"
                :disabled="!hydrated || isPending"
                data-testid="hr-recruitment-form-job"
                @update:model-value="jobId = $event ? Number($event) : null"
              />
            </UFormField>
            <div class="liwan-auto-grid gap-4">
              <UFormField :label="t('hrRecruitment.form.email')" name="hr-recruitment-email" data-field="email_from" :error="emailError">
                <UInput id="hr-recruitment-email" v-model="emailFrom" type="email" dir="ltr" class="w-full" :disabled="!hydrated || isPending" data-testid="hr-recruitment-email" />
              </UFormField>
              <UFormField :label="t('hrRecruitment.form.phone')" name="hr-recruitment-phone" data-field="partner_phone">
                <UInput id="hr-recruitment-phone" v-model="partnerPhone" type="tel" dir="ltr" class="w-full" :disabled="!hydrated || isPending" data-testid="hr-recruitment-phone" />
              </UFormField>
            </div>
            <UFormField :label="t('hrRecruitment.form.availability')" name="hr-recruitment-availability" data-field="availability" :hint="t('hrRecruitment.form.availabilityHint')">
              <SharedDateField id="hr-recruitment-availability" v-model="availability" :disabled="!hydrated || isPending" />
            </UFormField>
          </div>
        </SharedFormSection>
        <SharedFormActions>
          <span class="text-xs text-muted">{{ t('hrRecruitment.form.requiredHint') }}</span>
          <div class="ms-auto flex flex-wrap items-center gap-2">
            <UButton type="button" color="neutral" variant="outline" :to="backTo" :label="t('app.cancel')" />
            <UButton type="submit" color="primary" :disabled="!hydrated || isPending" :loading="isPending" :label="t('hrRecruitment.form.submit')" data-testid="hr-recruitment-submit" />
          </div>
        </SharedFormActions>
      </UForm>
    </SharedPageState>
  </SharedCreatePanel>
</template>
