<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { HrCompensationWriteSchema, type HrCompensation, type HrPayrollRelationship } from '@liwan/contracts'
import { refDebounced } from '@vueuse/core'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { ApiError } from '@/composables/useApi'
import { saveErrorMessage } from '@/utils/formFeedback'
import { parseMoneyInput } from '@/utils/moneyInput'
import { payrollFieldError } from '@/utils/payrollErrors'

// The compensation editor of one employee. The bank is picked from the bank catalog, and the nationality is
// read-only: the server derives it from the employee record. A save carries the revision of the record the form was
// seeded from; a 409 keeps what was typed and blocks another save until the user reloads the latest record.
const props = defineProps<{
  employeeId: number
  compensation: HrCompensation | null
  backTo: RouteLocationRaw
  reloadCompensation: () => Promise<HrCompensation | null>
}>()
const emit = defineEmits<{ saved: [compensation: HrCompensation] }>()

const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const { mutateAsync: save, isPending } = useSaveHrCompensation(() => props.employeeId)

const basicWage = ref('')
const housingAllowance = ref('')
const transportAllowance = ref('')
const otherAllowance = ref('')
const iban = ref('')
const gosiNumber = ref('')
const gosiRegistrationDate = ref<string | null>(null)
const relationshipType = ref<HrPayrollRelationship>('employee')
// GOSI and end of service apply by default to an employee only; the switch below is the fact payroll reads.
const benefitsDefault = (relationship: HrPayrollRelationship) => relationship === 'employee'
const statutoryBenefits = ref(true)
const switchReset = ref(false)
const relationshipItems = usePayrollRelationshipItems()
const bankSearch = ref('')
// The server filters the catalog by the typed text, so the picker never holds only a first page.
const banks = useHrPayrollBanks(refDebounced(bankSearch, 250))
const bankId = ref<number | null>(null)
// The bank on record is always an option, so the picker shows it before (or without) the catalog.
const bankItems = computed(() => {
  const items = (banks.data.value?.items ?? []).map(bank => ({ value: bank.id, label: bank.name }))
  const current = props.compensation?.bank
  return current && !items.some(item => item.value === current.id) ? [{ value: current.id, label: current.name }, ...items] : items
})
const savedState = ref('')
// The revision of the record the fields were filled from (0 before the first save), never a newer one from the cache.
const revision = ref(0)
const attempted = ref(false)
const { failure: formError, conflict, reloading, reloadFailure, reload } = usePayrollConflict(() => props.reloadCompensation(), seed)

const amountText = (value: number | undefined) => value === undefined ? '' : String(value)
// A field may hold text or a number (a numeric input emits numbers), so the parse accepts both.
const state = () => JSON.stringify([basicWage.value, housingAllowance.value, transportAllowance.value, otherAllowance.value, iban.value, bankId.value, gosiNumber.value, gosiRegistrationDate.value, relationshipType.value, statutoryBenefits.value])
const dirty = computed(() => savedState.value !== state())

function seed(record: HrCompensation | null) {
  basicWage.value = amountText(record?.basic_wage)
  housingAllowance.value = amountText(record?.housing_allowance ?? 0)
  transportAllowance.value = amountText(record?.transport_allowance ?? 0)
  otherAllowance.value = amountText(record?.other_allowance ?? 0)
  iban.value = record?.iban ?? ''
  bankId.value = record?.bank?.id ?? null
  gosiNumber.value = record?.gosi_number ?? ''
  gosiRegistrationDate.value = record?.gosi_registration_date ?? null
  relationshipType.value = record?.relationship_type ?? 'employee'
  statutoryBenefits.value = record?.statutory_benefits_apply ?? benefitsDefault(relationshipType.value)
  switchReset.value = false
  revision.value = record?.revision ?? 0
  savedState.value = state()
}
// A new type brings its own default for the switch; the customer may still override it.
function changeRelationship(relationship: HrPayrollRelationship) {
  if (relationship === relationshipType.value) return
  relationshipType.value = relationship
  statutoryBenefits.value = benefitsDefault(relationship)
  switchReset.value = true
}
// A background refetch must not discard unsaved edits: re-seed only a clean form or another employee.
seed(props.compensation)
watch(() => props.compensation, (record) => { if (!dirty.value) seed(record) })
watch(() => props.employeeId, () => seed(props.compensation))

const compactIban = () => iban.value.replace(/\s+/g, '').toUpperCase()
// Arabic-Indic digits and the Arabic decimal mark are accepted; anything unparsable becomes NaN, which the schema refuses.
function parseAmount(value: number | string) {
  const parsedAmount = parseMoneyInput(String(value), 2)
  return parsedAmount.ok ? parsedAmount.value : Number.NaN
}
const body = computed(() => ({
  basic_wage: parseAmount(basicWage.value),
  housing_allowance: parseAmount(housingAllowance.value),
  transport_allowance: parseAmount(transportAllowance.value),
  other_allowance: parseAmount(otherAllowance.value),
  iban: compactIban() || null,
  bank_id: bankId.value,
  gosi_number: gosiNumber.value.trim() || null,
  gosi_registration_date: gosiRegistrationDate.value,
  relationship_type: relationshipType.value,
  statutory_benefits_apply: statutoryBenefits.value,
  revision: revision.value,
}))
const parsed = computed(() => HrCompensationWriteSchema.safeParse(body.value))
function invalid(key: keyof typeof body.value) {
  return !parsed.value.success && parsed.value.error.issues.some(issue => issue.path[0] === key)
}
function fieldError(key: keyof typeof body.value, message: string) {
  if (attempted.value && invalid(key)) return message
  return payrollFieldError(formError.value, t, key)
}
function moneyFieldError(key: 'basic_wage' | 'housing_allowance' | 'transport_allowance' | 'other_allowance', message: string) {
  if (invalid(key)) return message
  return payrollFieldError(formError.value, t, key)
}
const summaryErrors = computed<ErrorSummaryItem[]>(() => {
  if (!attempted.value) return []
  const fields: Array<[keyof typeof body.value, string]> = [
    ['relationship_type', t('errors.generic')],
    ['statutory_benefits_apply', t('errors.generic')],
    ['basic_wage', t('hrPayroll.compensation.basicWageInvalid')],
    ['housing_allowance', t('hrPayroll.compensation.amountInvalid')],
    ['transport_allowance', t('hrPayroll.compensation.amountInvalid')],
    ['other_allowance', t('hrPayroll.compensation.amountInvalid')],
    ['iban', t('hrPayroll.compensation.ibanInvalid')],
    ['bank_id', t('errors.generic')],
    ['gosi_number', t('errors.generic')],
    ['gosi_registration_date', t('errors.generic')],
  ]
  const list: ErrorSummaryItem[] = []
  for (const [key, fallback] of fields) {
    const message = fieldError(key, fallback)
    if (message) list.push({ field: key, message })
  }
  return list
})
const errorMessage = computed(() => {
  if (conflict.value) return t('hrPayroll.compensation.conflict')
  return formError.value ? saveErrorMessage(formError.value, t('errors.generic'), t('errors.saveUncertain')) : undefined
})
const showAlert = computed(() => !!formError.value && !(formError.value instanceof ApiError && formError.value.field))

async function focusFirstInvalid(field?: string) {
  await nextTick()
  if (typeof document === 'undefined') return
  const target = field || summaryErrors.value[0]?.field
  if (target) focusFormField(document, target)
}

async function submit() {
  if (!hydrated.value || isPending.value || reloading.value || conflict.value) return
  attempted.value = true
  formError.value = null
  if (!parsed.value.success) {
    await focusFirstInvalid()
    return
  }
  try {
    const record = await save(parsed.value.data)
    savedState.value = state()
    revision.value = record.revision
    attempted.value = false
    switchReset.value = false
    emit('saved', record)
    toast.add({ title: t('hrPayroll.compensation.saved'), color: 'success' })
  } catch (error) {
    formError.value = error
    if (error instanceof ApiError && error.field) await focusFirstInvalid(error.field)
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="{ relationshipType, statutoryBenefits, basicWage, housingAllowance, transportAllowance, otherAllowance, iban, bankId, gosiNumber, gosiRegistrationDate }" class="liwan-form" method="post" novalidate data-testid="hr-compensation-form" @submit="submit">
    <UAlert v-if="showAlert" role="alert" color="error" variant="subtle" :title="t('hrPayroll.compensation.saveError')" :description="errorMessage" />
    <UButton v-if="conflict" type="button" class="justify-self-start" color="neutral" variant="outline" :label="t('hrPayroll.revision.reload')" :loading="reloading" :disabled="!hydrated || reloading" data-testid="hr-compensation-reload" @click="reload" />
    <UAlert v-if="reloadFailure" role="alert" color="error" variant="subtle" :title="t('hrPayroll.revision.reloadError')" />
    <SharedErrorSummary v-if="summaryErrors.length > 1" :title="t('hr.form.errorSummary')" :errors="summaryErrors" />
    <SharedFormSection panel :title="t('hrPayroll.compensation.relationshipSection')" :description="t('hrPayroll.compensation.relationshipHint')">
      <div class="liwan-auto-grid">
        <UFormField :label="t('hrPayroll.compensation.relationship')" name="hr-compensation-relationship" data-field="relationship_type" required :error="fieldError('relationship_type', t('errors.generic'))">
          <USelect id="hr-compensation-relationship" :model-value="relationshipType" class="w-full" :items="relationshipItems" :disabled="!hydrated || isPending" data-testid="hr-compensation-relationship" @update:model-value="changeRelationship" />
        </UFormField>
      </div>
      <SharedSettingRow :label="t('hrPayroll.compensation.statutoryBenefits')" :description="t('hrPayroll.compensation.statutoryBenefitsHint')">
        <USwitch v-model="statutoryBenefits" :aria-label="t('hrPayroll.compensation.statutoryBenefits')" :disabled="!hydrated || isPending" data-testid="hr-compensation-statutory-benefits" />
      </SharedSettingRow>
      <p v-if="switchReset" class="text-[0.8125rem] leading-5 text-muted" role="status" data-testid="hr-compensation-statutory-reset">{{ t('hrPayroll.compensation.statutoryBenefitsReset') }}</p>
      <HrPayrollRelationshipWarning :relationship="relationshipType" :statutory-benefits="statutoryBenefits" />
    </SharedFormSection>
    <SharedFormSection panel :title="t('hrPayroll.compensation.wageSection')" :description="t('hrPayroll.compensation.wageHint')">
      <div class="liwan-auto-grid">
        <SharedMoneyField
          v-model="basicWage"
          name="basic_wage"
          :label="t('hrPayroll.compensation.basicWage')"
          :unit="t('hrPayroll.currency')"
          required
          :error="moneyFieldError('basic_wage', t('hrPayroll.compensation.basicWageInvalid'))"
          :submitted="attempted"
          :disabled="!hydrated || isPending"
        />
        <SharedMoneyField
          v-model="housingAllowance"
          name="housing_allowance"
          :label="t('hrPayroll.compensation.housingAllowance')"
          :unit="t('hrPayroll.currency')"
          :error="moneyFieldError('housing_allowance', t('hrPayroll.compensation.amountInvalid'))"
          :submitted="attempted"
          :disabled="!hydrated || isPending"
        />
        <SharedMoneyField
          v-model="transportAllowance"
          name="transport_allowance"
          :label="t('hrPayroll.compensation.transportAllowance')"
          :unit="t('hrPayroll.currency')"
          :error="moneyFieldError('transport_allowance', t('hrPayroll.compensation.amountInvalid'))"
          :submitted="attempted"
          :disabled="!hydrated || isPending"
        />
        <SharedMoneyField
          v-model="otherAllowance"
          name="other_allowance"
          :label="t('hrPayroll.compensation.otherAllowance')"
          :unit="t('hrPayroll.currency')"
          :error="moneyFieldError('other_allowance', t('hrPayroll.compensation.amountInvalid'))"
          :submitted="attempted"
          :disabled="!hydrated || isPending"
        />
      </div>
    </SharedFormSection>
    <SharedFormSection panel :title="t('hrPayroll.compensation.bankSection')" :description="t('hrPayroll.compensation.bankHint')">
      <div class="liwan-auto-grid">
        <UFormField :label="t('hrPayroll.compensation.iban')" name="hr-compensation-iban" data-field="iban" :error="fieldError('iban', t('hrPayroll.compensation.ibanInvalid'))">
          <UInput id="hr-compensation-iban" v-model="iban" dir="ltr" class="w-full" :placeholder="t('hrPayroll.compensation.ibanPlaceholder')" :disabled="!hydrated || isPending" />
        </UFormField>
        <UFormField :label="t('hrPayroll.compensation.bank')" name="hr-compensation-bank" data-field="bank_id" :error="fieldError('bank_id', t('errors.generic'))">
          <USelectMenu
            id="hr-compensation-bank" v-model:search-term="bankSearch" :model-value="bankId ?? undefined" class="w-full" value-key="value" ignore-filter :items="bankItems" :loading="banks.isFetching.value"
            :placeholder="t('hrPayroll.compensation.bankPlaceholder')" :search-input="{ placeholder: t('hrPayroll.compensation.bankSearch') }"
            :disabled="!hydrated || isPending" data-testid="hr-compensation-bank" @update:model-value="bankId = $event ?? null"
          />
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormSection panel :title="t('hrPayroll.compensation.gosiSection')">
      <div class="liwan-auto-grid">
        <UFormField :label="t('hrPayroll.compensation.gosiNumber')" name="hr-compensation-gosi" data-field="gosi_number" :error="fieldError('gosi_number', t('errors.generic'))">
          <UInput id="hr-compensation-gosi" v-model="gosiNumber" dir="ltr" class="w-full" :disabled="!hydrated || isPending" />
        </UFormField>
        <UFormField :label="t('hrPayroll.compensation.gosiRegistrationDate')" name="hr-compensation-gosi-date" data-field="gosi_registration_date" :error="fieldError('gosi_registration_date', t('errors.generic'))">
          <SharedDateField id="hr-compensation-gosi-date" v-model="gosiRegistrationDate" :disabled="!hydrated || isPending" />
        </UFormField>
        <UFormField :label="t('hrPayroll.compensation.nationality')" name="hr-compensation-nationality" :help="t('hrPayroll.compensation.nationalityHint')">
          <UInput id="hr-compensation-nationality" class="w-full" :model-value="compensation?.nationality?.name ?? ''" readonly disabled />
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormActions>
      <span class="me-auto text-xs text-muted">{{ t('hrPayroll.compensation.formHint') }}</span>
      <UButton type="button" color="neutral" variant="outline" :to="props.backTo" :label="t('app.cancel')" />
      <UButton type="submit" color="primary" :disabled="!hydrated || isPending || reloading || conflict" :loading="isPending" :label="t('app.saveChanges')" data-testid="hr-compensation-submit" />
    </SharedFormActions>
  </UForm>
</template>
