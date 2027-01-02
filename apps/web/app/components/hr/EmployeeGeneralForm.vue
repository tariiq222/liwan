<script setup lang="ts">
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { saveErrorMessage } from '@/utils/formFeedback'
import { ApiError } from '@/composables/useApi'
import type { HrDepartment } from '@/composables/useHrDepartments'
import { useCreateHrEmployee, useUpdateHrEmployee, type HrEmployee } from '@/composables/useHrEmployees'
import { useHrCountries } from '@/composables/useHrCountries'
import EmployeeSearchSelect from '@/components/hr/EmployeeSearchSelect.vue'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'
import { refDebounced } from '@vueuse/core'
import type { RouteLocationRaw } from 'vue-router'

type EmployeeStep = 'general' | 'assignment'
// The server's rule for the number (the stock badge ID): Latin letters and digits, at most 18.
const EMPLOYEE_NUMBER = /^[A-Za-z0-9]{1,18}$/

const props = defineProps<{ employee?: HrEmployee | null; departments: HrDepartment[]; employees: HrEmployee[]; backTo: RouteLocationRaw; activeStep?: EmployeeStep }>()
const emit = defineEmits<{ saved: [employee: HrEmployee]; next: []; prev: []; 'error-step': [step: EmployeeStep] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const { can } = useAccess()
const toast = useToast()
const isStepped = computed(() => props.activeStep !== undefined)
const formError = ref<unknown>(null)
// A badly formed number never leaves the form, so a server refusal of this field means another employee holds it.
const numberTaken = computed(() => formError.value instanceof ApiError && formError.value.field === 'employee_number' ? t('hr.employee.employeeNumberTaken') : undefined)
const errorMessage = computed(() => formError.value ? numberTaken.value ?? saveErrorMessage(formError.value, t('errors.generic'), t('errors.saveUncertain')) : undefined)
const nameError = ref<string>()
const emailError = ref<string>()
const noticeError = ref<string>()
const numberError = ref<string>()
const GENERAL_SERVER_FIELDS = new Set(['name', 'job_title', 'employee_number', 'work_email', 'work_phone', 'nationality_id'])
const ASSIGNMENT_SERVER_FIELDS = new Set(['department_id', 'parent_id'])
function stepForServerField(field: string | undefined): EmployeeStep | null {
  if (!field) return null
  if (GENERAL_SERVER_FIELDS.has(field)) return 'general'
  if (ASSIGNMENT_SERVER_FIELDS.has(field)) return 'assignment'
  return null
}
function fieldError(field: string) {
  if (field === 'name' && nameError.value) return nameError.value
  if (field === 'work_email' && emailError.value) return emailError.value
  if (field === 'contract.notice_period_days' && noticeError.value) return noticeError.value
  if (field === 'employee_number') return numberError.value ?? numberTaken.value
  return formError.value instanceof ApiError && formError.value.field === field ? formError.value.message : undefined
}
const canManage = computed(() => can('hr.employees.manage'))
// The manager is always the customer's; the work email once the record exists, and the phone of someone with an account.
const emailLocked = computed(() => supportLocked.value && !!props.employee)
const phoneLocked = computed(() => supportLocked.value && !!props.employee?.user_id)
const name = ref(''); const email = ref(''); const originalEmail = ref(''); const phone = ref(''); const jobTitle = ref(''); const departmentId = ref<number | null>(null); const managerId = ref<number | null>(null); const nationalityId = ref<number | null>(null); const employeeNumber = ref('')
watch(employeeNumber, () => { numberError.value = undefined; if (numberTaken.value) formError.value = null })
watch(name, () => { nameError.value = undefined })
watch(email, () => { emailError.value = undefined })
// The contract block exists on the detail shape of a managed employee; the form edits its dates and notice period.
const contractStart = ref<string | null>(null); const contractEnd = ref<string | null>(null); const probationEnd = ref<string | null>(null); const identityExpiry = ref<string | null>(null); const noticeDays = ref('')
watch(noticeDays, () => { noticeError.value = undefined })
const hasContract = computed(() => !!props.employee?.contract)
const contractOrderError = computed(() => contractStart.value && contractEnd.value && contractEnd.value < contractStart.value ? t('hr.employee.contract.endBeforeStart') : undefined)
const noticeValid = computed(() => /^\d{1,4}$/.test(String(noticeDays.value).trim()))
const attempted = ref(false)
const summaryErrors = computed<ErrorSummaryItem[]>(() => {
  if (!attempted.value) return []
  const list: ErrorSummaryItem[] = []
  const add = (field: string, message?: string) => { if (message) list.push({ field, message }) }
  add('name', fieldError('name'))
  add('job_title', fieldError('job_title'))
  add('employee_number', fieldError('employee_number'))
  add('work_email', fieldError('work_email'))
  add('work_phone', fieldError('work_phone'))
  add('nationality_id', fieldError('nationality_id'))
  add('department_id', fieldError('department_id'))
  add('parent_id', fieldError('parent_id'))
  if (hasContract.value) {
    add('contract.start_date', fieldError('contract.start_date'))
    add('contract.end_date', contractOrderError.value ?? fieldError('contract.end_date'))
    add('contract.probation_end_date', fieldError('contract.probation_end_date'))
    add('contract.identity_expiry_date', fieldError('contract.identity_expiry_date'))
    add('contract.notice_period_days', fieldError('contract.notice_period_days'))
  }
  return list
})
function contractPatch() {
  const current = props.employee?.contract
  if (!current) return undefined
  const patch: Record<string, string | number | null> = {}
  if (contractStart.value !== current.start_date) patch.start_date = contractStart.value
  if (contractEnd.value !== current.end_date) patch.end_date = contractEnd.value
  if (probationEnd.value !== current.probation_end_date) patch.probation_end_date = probationEnd.value
  if (identityExpiry.value !== current.identity_expiry_date) patch.identity_expiry_date = identityExpiry.value
  if (Number(noticeDays.value) !== current.notice_period_days) patch.notice_period_days = Number(noticeDays.value)
  return Object.keys(patch).length ? patch : undefined
}
const countrySearch = ref('')
const countriesQuery = useHrCountries(refDebounced(countrySearch, 250), canManage)
const countryItems = computed(() => {
  const items = new Map<number, string>()
  const selected = props.employee?.nationality
  if (selected) items.set(selected.id, selected.name)
  for (const country of countriesQuery.data.value?.items ?? []) items.set(country.id, country.name)
  return [...items].map(([value, label]) => ({ value, label }))
})
const departmentOptions = computed(() => [{ value: 'none', label: t('hr.depts.none') }, ...props.departments.map(department => ({ value: String(department.id), label: department.name }))])
const savedState = ref('')
const { mutateAsync: create, isPending: creating } = useCreateHrEmployee()
const { mutateAsync: update, isPending: updating } = useUpdateHrEmployee()
const isPending = computed(() => creating.value || updating.value)
const emailChanged = computed(() => !!props.employee && email.value !== originalEmail.value)
function state() { return JSON.stringify([name.value, email.value, phone.value, jobTitle.value, departmentId.value, managerId.value, nationalityId.value, contractStart.value, contractEnd.value, probationEnd.value, identityExpiry.value, noticeDays.value, employeeNumber.value]) }
const dirty = computed(() => savedState.value !== state())
watch(() => props.employee, (employee) => {
  name.value = employee?.name ?? ''
  email.value = employee?.work_email ?? ''
  originalEmail.value = employee?.work_email ?? ''
  phone.value = employee?.work_phone ?? ''
  jobTitle.value = employee?.job_title ?? ''
  departmentId.value = employee?.department?.id ?? null
  managerId.value = employee?.manager?.id ?? null
  nationalityId.value = employee?.nationality?.id ?? null
  employeeNumber.value = employee?.employee_number ?? ''
  contractStart.value = employee?.contract?.start_date ?? null
  contractEnd.value = employee?.contract?.end_date ?? null
  probationEnd.value = employee?.contract?.probation_end_date ?? null
  identityExpiry.value = employee?.contract?.identity_expiry_date ?? null
  noticeDays.value = employee?.contract ? String(employee.contract.notice_period_days) : ''
  attempted.value = false
  savedState.value = state()
}, { immediate: true })
function idOrNull(value: unknown) { return !value || value === 'none' ? null : Number(value) }
async function focusFirstInvalid(field?: string) {
  await nextTick()
  if (typeof document === 'undefined') return
  const target = field || summaryErrors.value[0]?.field
  if (target) focusFormField(document, target)
}
const off = computed(() => !canManage.value || !hydrated.value || isPending.value)
function checkEmployeeNumber() {
  const number = employeeNumber.value.trim()
  numberError.value = number && !EMPLOYEE_NUMBER.test(number) ? t('hr.employee.employeeNumberInvalid') : undefined
}
function validateStep(target: EmployeeStep): boolean {
  if (target === 'general') {
    attempted.value = true
    nameError.value = undefined
    emailError.value = undefined
    if (!name.value.trim()) nameError.value = t('hr.employee.nameRequired')
    checkEmployeeNumber()
    const emailInput = typeof document === 'undefined' ? null : document.getElementById('hr-employee-email') as HTMLInputElement | null
    if (email.value.trim() && emailInput && !emailInput.validity.valid) emailError.value = t('hr.employee.emailInvalid')
    const firstGeneral = nameError.value ? 'name' : numberError.value ? 'employee_number' : emailError.value ? 'work_email' : undefined
    if (firstGeneral) {
      void focusFirstInvalid(firstGeneral)
      return false
    }
    return true
  }
  return true
}
let submitting = false
async function submit() {
  if (off.value || submitting) return
  attempted.value = true
  nameError.value = undefined
  emailError.value = undefined
  noticeError.value = undefined
  formError.value = null
  if (isStepped.value) {
    if (!validateStep('general')) {
      emit('error-step', 'general')
      return
    }
  } else {
    if (!name.value.trim()) nameError.value = t('hr.employee.nameRequired')
    checkEmployeeNumber()
    const emailInput = typeof document === 'undefined' ? null : document.getElementById('hr-employee-email') as HTMLInputElement | null
    if (email.value.trim() && emailInput && !emailInput.validity.valid) emailError.value = t('hr.employee.emailInvalid')
    if (hasContract.value && !noticeValid.value) noticeError.value = t('hr.employee.contract.noticeInvalid')
    const firstClientField = nameError.value
      ? 'name'
      : numberError.value
        ? 'employee_number'
        : emailError.value
        ? 'work_email'
        : hasContract.value && contractOrderError.value
          ? 'contract.end_date'
          : noticeError.value
            ? 'contract.notice_period_days'
            : undefined
    if (firstClientField) {
      await focusFirstInvalid(firstClientField)
      return
    }
  }
  submitting = true
  const number = employeeNumber.value.trim()
  const numberChanged = number !== (props.employee?.employee_number ?? '')
  // A locked field is left out, so a stale form never sends it as a change.
  const guarded = {
    ...(emailLocked.value ? {} : { work_email: email.value.trim() }),
    ...(phoneLocked.value ? {} : { work_phone: phone.value }),
    ...(supportLocked.value ? {} : { parent_id: managerId.value }),
  }
  try {
    const employee = props.employee
      ? await update({ id: props.employee.id, patch: { name: name.value.trim(), ...guarded, job_title: jobTitle.value, department_id: departmentId.value, nationality_id: nationalityId.value, ...(numberChanged ? { employee_number: number || null } : {}), contract: contractPatch() } })
      : await create({ name: name.value.trim(), ...guarded, job_title: jobTitle.value, department_id: departmentId.value, nationality_id: nationalityId.value, ...(number ? { employee_number: number } : {}) })
    savedState.value = state()
    formError.value = null
    attempted.value = false
    emit('saved', employee)
    toast.add({ title: t('hr.employee.saved'), color: 'success' })
  } catch (error) {
    formError.value = error
    if (error instanceof ApiError && error.field) {
      if (isStepped.value) {
        const targetStep = stepForServerField(error.field)
        if (targetStep) emit('error-step', targetStep)
      }
      await focusFirstInvalid(error.field)
    }
  } finally { submitting = false }
}
function onFormSubmit() {
  if (off.value || submitting) return
  if (isStepped.value && props.activeStep !== 'assignment') {
    emit('next')
    return
  }
  return submit()
}
defineExpose({ validateStep, submit, isPending })
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="{ name, employeeNumber, email, phone, jobTitle, departmentId, managerId, nationalityId, contractStart, contractEnd, probationEnd, identityExpiry, noticeDays }" class="liwan-form" method="post" :loading-auto="false" novalidate data-testid="hr-employee-form" @submit="onFormSubmit">
    <UAlert v-if="formError" role="alert" color="error" variant="subtle" :title="t('hr.form.saveError')" :description="errorMessage" data-testid="hr-employee-error" />
    <SharedErrorSummary v-if="summaryErrors.length > 1" :title="t('hr.form.errorSummary')" :errors="summaryErrors" />
    <div v-show="!isStepped || props.activeStep === 'general'" data-testid="hr-employee-step-general">
      <SharedFormSection panel :title="t('hr.employee.general')" :description="t('hr.employee.generalHint')">
        <div class="liwan-auto-grid">
          <UFormField :label="t('hr.employee.name')" name="hr-employee-name" data-field="name" required :error="fieldError('name')">
            <UInput id="hr-employee-name" v-model="name" class="w-full" :disabled="off" required />
          </UFormField>
          <UFormField :label="t('hr.employee.jobTitle')" name="hr-employee-job" data-field="job_title" :error="fieldError('job_title')">
            <UInput id="hr-employee-job" v-model="jobTitle" class="w-full" :disabled="off" />
          </UFormField>
          <UFormField :label="t('hr.employee.employeeNumber')" name="hr-employee-number" data-field="employee_number" :help="t('hr.employee.employeeNumberHint')" :error="fieldError('employee_number')">
            <UInput id="hr-employee-number" v-model="employeeNumber" dir="ltr" class="w-full" :disabled="off" />
          </UFormField>
          <UFormField :label="t('hr.employee.workEmail')" name="hr-employee-email" data-field="work_email" :error="fieldError('work_email')" :help="emailLocked ? supportReason : props.employee?.access && emailChanged ? t('hr.employee.fixedLogin') : undefined">
            <UInput id="hr-employee-email" v-model="email" type="email" dir="ltr" class="w-full" :disabled="off || emailLocked" />
          </UFormField>
          <UFormField :label="t('hr.employee.workPhone')" name="hr-employee-phone" data-field="work_phone" :error="fieldError('work_phone')" :help="phoneLocked ? supportReason : undefined">
            <UInput id="hr-employee-phone" v-model="phone" type="tel" dir="ltr" class="w-full" :disabled="off || phoneLocked" />
          </UFormField>
          <UFormField :label="t('hr.employee.nationality')" name="hr-employee-nationality" data-field="nationality_id" :help="t('hr.employee.nationalityHint')" :error="fieldError('nationality_id')">
            <USelectMenu
              id="hr-employee-nationality" v-model:search-term="countrySearch" :model-value="nationalityId ?? undefined" class="w-full" value-key="value" :items="countryItems" ignore-filter
              :loading="countriesQuery.isFetching.value" :placeholder="t('hr.employee.nationalityPlaceholder')" :search-input="{ placeholder: t('hr.employee.nationalitySearch') }" :disabled="off"
              data-testid="hr-employee-nationality" @update:model-value="nationalityId = idOrNull($event)"
            />
          </UFormField>
        </div>
      </SharedFormSection>
    </div>
    <div v-show="!isStepped || props.activeStep === 'assignment'" data-testid="hr-employee-step-assignment">
      <SharedFormSection panel :title="t('hr.employee.assignment')">
        <div class="liwan-auto-grid">
          <UFormField :label="t('hr.employee.department')" name="hr-employee-department" data-field="department_id" :error="fieldError('department_id')">
            <USelect :model-value="departmentId ? String(departmentId) : 'none'" :items="departmentOptions" class="w-full" :disabled="off" @update:model-value="departmentId = idOrNull($event)" />
          </UFormField>
          <UFormField :label="t('hr.employee.manager')" name="hr-employee-manager" data-field="parent_id" class="min-w-0" :error="fieldError('parent_id')" :help="supportReason">
            <EmployeeSearchSelect
              id="hr-employee-manager"
              managers
              :model-value="managerId"
              :any-label="t('hr.depts.none')"
              :placeholder="t('hr.depts.none')"
              :initial-options="props.employees"
              :current-option="props.employee?.manager"
              :exclude-id="props.employee?.id"
              :disabled="off || supportLocked"
              test-id="hr-employee-manager"
              @update:model-value="managerId = $event"
            />
          </UFormField>
        </div>
      </SharedFormSection>
    </div>
    <SharedFormSection v-if="hasContract" panel :title="t('hr.employee.contract.title')" :description="t('hr.employee.contract.hint')">
      <div class="liwan-auto-grid" data-testid="hr-employee-contract">
        <UFormField :label="t('hr.employee.contract.start')" name="hr-contract-start" data-field="contract.start_date" :error="fieldError('contract.start_date')">
          <SharedDateField id="hr-contract-start" v-model="contractStart" :disabled="off" />
        </UFormField>
        <UFormField :label="t('hr.employee.contract.end')" name="hr-contract-end" data-field="contract.end_date" :error="contractOrderError ?? fieldError('contract.end_date')">
          <SharedDateField id="hr-contract-end" v-model="contractEnd" :min-value="contractStart" :disabled="off" />
        </UFormField>
        <UFormField :label="t('hr.employee.contract.probationEnd')" name="hr-contract-probation" data-field="contract.probation_end_date" :error="fieldError('contract.probation_end_date')">
          <SharedDateField id="hr-contract-probation" v-model="probationEnd" :disabled="off" />
        </UFormField>
        <UFormField :label="t('hr.employee.contract.identityExpiry')" name="hr-contract-identity" data-field="contract.identity_expiry_date" :error="fieldError('contract.identity_expiry_date')">
          <SharedDateField id="hr-contract-identity" v-model="identityExpiry" :disabled="off" />
        </UFormField>
        <UFormField :label="t('hr.employee.contract.noticeDays')" name="hr-contract-notice" data-field="contract.notice_period_days" :error="fieldError('contract.notice_period_days')">
          <UInput id="hr-contract-notice" v-model="noticeDays" type="number" min="0" dir="ltr" inputmode="numeric" class="w-full" :disabled="off" />
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormActions v-if="isStepped">
      <div class="flex flex-wrap items-center gap-2">
        <UButton
          v-if="props.activeStep === 'general'"
          type="button"
          color="neutral"
          variant="outline"
          :to="props.backTo"
          :disabled="off"
          :label="t('app.cancel')"
          data-testid="hr-employee-cancel"
        />
        <template v-else>
          <UButton
            type="button"
            color="neutral"
            variant="outline"
            icon="i-lucide-arrow-left"
            :ui="{ leadingIcon: 'rtl:rotate-180' }"
            :disabled="off"
            :label="t('states.previous')"
            data-testid="hr-employee-prev"
            @click="emit('prev')"
          />
          <UButton
            type="button"
            color="neutral"
            variant="ghost"
            :to="props.backTo"
            :disabled="off"
            :label="t('app.cancel')"
            data-testid="hr-employee-cancel"
          />
        </template>
      </div>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton
          v-if="props.activeStep !== 'assignment'"
          type="submit"
          color="primary"
          trailing-icon="i-lucide-arrow-right"
          :ui="{ trailingIcon: 'rtl:rotate-180' }"
          :disabled="off"
          :label="t('states.next')"
          data-testid="hr-employee-next"
        />
        <UButton
          v-else
          type="submit"
          color="primary"
          icon="i-lucide-check"
          :disabled="off"
          :loading="isPending"
          :label="t(props.employee ? 'app.saveChanges' : 'app.create')"
          data-testid="hr-employee-submit"
        />
      </div>
    </SharedFormActions>
    <SharedFormActions v-else>
      <span class="me-auto text-xs text-muted">{{ t('hr.employee.formHint') }}</span>
      <UButton type="button" color="neutral" variant="outline" :to="props.backTo" :label="t('app.cancel')" />
      <UButton type="submit" color="primary" :disabled="off" :loading="isPending" :label="t(props.employee ? 'app.saveChanges' : 'app.create')" data-testid="hr-employee-submit" />
    </SharedFormActions>
  </UForm>
</template>
