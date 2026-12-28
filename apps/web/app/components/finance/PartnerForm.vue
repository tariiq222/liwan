<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { refDebounced } from '@vueuse/core'
import { ApiError } from '@/composables/useApi'
import { saveErrorMessage } from '@/utils/formFeedback'
import type { FinancePartnerKind } from '@/composables/finance/financePartnerParams'
import { useCreateFinancePartner, useFinanceCountries, useFinanceStates, useUpdateFinancePartner, type FinancePartnerDetail } from '@/composables/finance/useFinancePartners'
import { useFiscalPositionOptions } from '@/composables/finance/useFiscalPositions'

const props = defineProps<{
  partner?: FinancePartnerDetail | null
  backTo: RouteLocationRaw
  /** The kind the list was filtered to when the form was opened; a new partner starts as that kind. */
  initialKind?: FinancePartnerKind | null
}>()
const emit = defineEmits<{ saved: [partner: FinancePartnerDetail] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const canManage = computed(() => can('finance.partners.manage'))
const canReadTaxes = computed(() => can('finance.taxes.read'))
const canManageTaxes = computed(() => can('finance.taxes.manage'))

const formError = ref<unknown>(null)
const errorMessage = computed(() => formError.value ? saveErrorMessage(formError.value, t('errors.generic'), t('errors.saveUncertain')) : undefined)
const nameError = ref<string>()
const nonResidentRefused = ref(false)
function fieldError(field: string) {
  if (field === 'name' && nameError.value) return nameError.value
  if (field === 'non_resident' && nonResidentRefused.value) return t('finance.partners.form.nonResidentForbidden')
  return formError.value instanceof ApiError && formError.value.field === field ? formError.value.message : undefined
}

const name = ref('')
const isCompany = ref(true)
const customer = ref(false)
const vendor = ref(false)
const vat = ref('')
const companyRegistry = ref('')
const street = ref('')
const city = ref('')
const countryId = ref<number | null>(null)
const stateId = ref<number | null>(null)
const fiscalPositionId = ref<number | null>(null)
const nonResident = ref(false)
watch(name, () => { nameError.value = undefined })

const AUTO_FISCAL_POSITION = 'auto'
const fiscalPositionsQuery = useFiscalPositionOptions(canManageTaxes)
const fiscalPositionOptions = computed(() => {
  const options = new Map<number, string>()
  for (const pos of fiscalPositionsQuery.data.value?.items ?? []) options.set(pos.id, pos.name)
  if (props.partner?.fiscal_position_override) {
    options.set(props.partner.fiscal_position_override.id, props.partner.fiscal_position_override.name)
  }
  return [
    { value: AUTO_FISCAL_POSITION, label: t('finance.partners.form.fiscalPositionAuto') },
    ...[...options].map(([value, label]) => ({ value: String(value), label })),
  ]
})
function chooseFiscalPosition(value: unknown) {
  fiscalPositionId.value = !value || value === AUTO_FISCAL_POSITION ? null : Number(value)
}

const countrySearch = ref('')
const countriesQuery = useFinanceCountries(refDebounced(countrySearch, 250))
const statesQuery = useFinanceStates(countryId)
const countryOptions = computed(() => {
  const options = new Map<number, string>()
  for (const country of countriesQuery.data.value?.items ?? []) options.set(country.id, country.name)
  if (props.partner?.country) options.set(props.partner.country.id, props.partner.country.name)
  return [{ value: 'none', label: t('finance.partners.form.none') }, ...[...options].map(([value, label]) => ({ value: String(value), label }))]
})
const stateOptions = computed(() => {
  const options = new Map<number, string>()
  for (const state of statesQuery.data.value?.items ?? []) options.set(state.id, state.name)
  if (props.partner?.state && countryId.value === props.partner.country?.id) options.set(props.partner.state.id, props.partner.state.name)
  return [{ value: 'none', label: t('finance.partners.form.none') }, ...[...options].map(([value, label]) => ({ value: String(value), label }))]
})
function idOrNull(value: unknown) { return !value || value === 'none' ? null : Number(value) }
function chooseCountry(value: unknown) { countryId.value = idOrNull(value); stateId.value = null }

/** The values a save sends, as the server stores them. */
function draftValues() {
  return {
    name: name.value.trim(),
    is_company: isCompany.value,
    customer: customer.value,
    vendor: vendor.value,
    vat: vat.value.trim(),
    company_registry: companyRegistry.value.trim(),
    street: street.value.trim(),
    city: city.value.trim(),
    country_id: countryId.value,
    state_id: stateId.value,
    non_resident: nonResident.value,
    fiscal_position_id: fiscalPositionId.value,
  }
}
type DraftValues = ReturnType<typeof draftValues>

function changedFields<T extends object>(from: T, to: T) {
  const changed: Partial<T> = {}
  for (const key in to) {
    if (to[key] !== from[key]) changed[key] = to[key]
  }
  return changed
}

/**
 * An edit sends only what the user changed from what the form was filled with, so a colleague's change to another field
 * is not undone. The state belongs to its country, so the two travel together.
 */
function editPatch(from: DraftValues, to: DraftValues) {
  const patch = changedFields(from, to)
  if ('country_id' in patch) patch.state_id = to.state_id
  if (!canManageTaxes.value) delete patch.fiscal_position_id
  return patch
}

/** A new partner without a country takes the company's, and the flags are sent only once set. */
function createBody({ country_id, non_resident, fiscal_position_id, ...body }: DraftValues) {
  return {
    ...body,
    ...(country_id ? { country_id } : {}),
    ...(non_resident ? { non_resident } : {}),
    ...(canManageTaxes.value && fiscal_position_id !== null ? { fiscal_position_id } : {}),
  }
}

const savedState = ref('')
function snapshot() { return JSON.stringify([name.value, isCompany.value, customer.value, vendor.value, vat.value, companyRegistry.value, street.value, city.value, countryId.value, stateId.value, fiscalPositionId.value, nonResident.value]) }
const dirty = computed(() => savedState.value !== snapshot())
// A refetch hands the form the same partner again: it must not wipe what the user typed, so the draft is replaced only
// for another partner or while nothing was typed. `filledValues` are the values the draft was filled with.
let initialised = false
let filledValues: DraftValues
watch(() => props.partner, (partner, previous) => {
  if (initialised && previous?.id === partner?.id && dirty.value) return
  initialised = true
  name.value = partner?.name ?? ''
  isCompany.value = partner?.is_company ?? true
  customer.value = partner?.customer ?? props.initialKind === 'customer'
  vendor.value = partner?.vendor ?? props.initialKind === 'vendor'
  vat.value = partner?.vat ?? ''
  companyRegistry.value = partner?.company_registry ?? ''
  street.value = partner?.street ?? ''
  city.value = partner?.city ?? ''
  countryId.value = partner?.country?.id ?? null
  stateId.value = partner?.state?.id ?? null
  fiscalPositionId.value = partner?.fiscal_position_override?.id ?? null
  nonResident.value = partner?.non_resident ?? false
  filledValues = draftValues()
  savedState.value = snapshot()
}, { immediate: true })

const { mutateAsync: create, isPending: creating } = useCreateFinancePartner()
const { mutateAsync: update, isPending: updating } = useUpdateFinancePartner()
const pending = computed(() => creating.value || updating.value)
const disabled = computed(() => !canManage.value || !hydrated.value || pending.value)

let submitting = false
async function submit() {
  if (!canManage.value || !hydrated.value || pending.value || submitting) return
  const values = draftValues()
  if (!values.name) {
    nameError.value = t('finance.partners.form.nameRequired')
    await nextTick()
    document.getElementById('finance-partner-name')?.focus()
    return
  }
  submitting = true
  nonResidentRefused.value = false
  let sentNonResident = false
  try {
    let saved: FinancePartnerDetail
    if (props.partner) {
      const patch = editPatch(filledValues, values)
      sentNonResident = 'non_resident' in patch
      saved = Object.keys(patch).length ? await update({ id: props.partner.id, patch }) : props.partner
    } else {
      const body = createBody(values)
      sentNonResident = 'non_resident' in body
      saved = await create(body)
    }
    filledValues = values
    savedState.value = snapshot()
    formError.value = null
    emit('saved', saved)
  } catch (error) {
    formError.value = error
    nonResidentRefused.value = error instanceof ApiError && error.status === 403 && sentNonResident
  } finally { submitting = false }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="{ name, vat }" class="liwan-form" method="post" :loading-auto="false" novalidate @submit="submit">
    <UAlert v-if="formError" role="alert" color="error" variant="subtle" :title="t('finance.partners.form.saveError')" :description="errorMessage" />
    <SharedFormSection panel :title="t('finance.partners.form.general')" :description="t('finance.partners.form.generalHint')">
      <div class="liwan-auto-grid">
        <UFormField :label="t('finance.partners.form.name')" name="finance-partner-name" required :error="fieldError('name')">
          <UInput id="finance-partner-name" v-model="name" class="w-full" :disabled="disabled" required />
        </UFormField>
        <UFormField :label="t('finance.partners.form.kinds')" name="finance-partner-kinds">
          <div class="flex flex-wrap items-center gap-x-6 gap-y-2">
            <UCheckbox id="finance-partner-customer" v-model="customer" :label="t('finance.partners.kind.customer')" :disabled="disabled" />
            <UCheckbox id="finance-partner-vendor" v-model="vendor" :label="t('finance.partners.kind.vendor')" :disabled="disabled" />
            <UCheckbox id="finance-partner-company" v-model="isCompany" :label="t('finance.partners.form.isCompany')" :disabled="disabled" />
          </div>
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormSection panel :title="t('finance.partners.form.tax')" :description="t('finance.partners.form.taxHint')">
      <div class="liwan-auto-grid">
        <UFormField :label="t('finance.partners.form.vat')" name="finance-partner-vat" :error="fieldError('vat')">
          <UInput id="finance-partner-vat" v-model="vat" dir="ltr" class="w-full" :disabled="disabled" inputmode="numeric" />
        </UFormField>
        <UFormField :label="t('finance.partners.form.companyRegistry')" name="finance-partner-registry" :error="fieldError('company_registry')">
          <UInput id="finance-partner-registry" v-model="companyRegistry" dir="ltr" class="w-full" :disabled="disabled" />
        </UFormField>
        <UFormField
          :label="t('finance.partners.form.residence')"
          :description="t('finance.partners.form.nonResidentHint')"
          name="finance-partner-non-resident"
          :error="fieldError('non_resident')"
        >
          <UCheckbox id="finance-partner-non-resident" v-model="nonResident" :label="t('finance.partners.form.nonResident')" :disabled="disabled" data-testid="finance-partner-non-resident" />
        </UFormField>
        <UFormField
          v-if="canManageTaxes"
          :label="t('finance.partners.form.fiscalPosition')"
          :description="t('finance.partners.form.fiscalPositionHint')"
          name="finance-partner-fiscal-position"
          :error="fieldError('fiscal_position_id')"
        >
          <div class="grid gap-2">
            <UAlert v-if="fiscalPositionsQuery.error.value" role="alert" color="error" variant="subtle" :title="t('finance.partners.form.fiscalPositionsError')">
              <template #actions><UButton type="button" color="neutral" variant="outline" size="sm" :disabled="disabled" :label="t('finance.partners.form.retry')" @click="fiscalPositionsQuery.refetch()" /></template>
            </UAlert>
            <USelect
              id="finance-partner-fiscal-position"
              class="w-full"
              :model-value="fiscalPositionId ? String(fiscalPositionId) : AUTO_FISCAL_POSITION"
              :items="fiscalPositionOptions"
              :loading="fiscalPositionsQuery.isLoading.value"
              :disabled="disabled"
              data-testid="finance-partner-fiscal-position"
              @update:model-value="chooseFiscalPosition"
            />
          </div>
        </UFormField>
        <UFormField
          v-else-if="canReadTaxes && props.partner"
          :label="t('finance.partners.form.fiscalPosition')"
          :description="t('finance.partners.form.fiscalPositionReadOnlyHint')"
        >
          <p class="py-1.5 text-sm text-highlighted" data-testid="finance-partner-fiscal-position-readonly">
            {{ props.partner.effective_fiscal_position?.name ?? t('finance.partners.form.fiscalPositionAuto') }}
          </p>
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormSection panel :title="t('finance.partners.form.address')">
      <div class="liwan-auto-grid">
        <UFormField :label="t('finance.partners.form.street')" name="finance-partner-street" :error="fieldError('street')">
          <UInput id="finance-partner-street" v-model="street" class="w-full" :disabled="disabled" />
        </UFormField>
        <UFormField :label="t('finance.partners.form.city')" name="finance-partner-city" :error="fieldError('city')">
          <UInput id="finance-partner-city" v-model="city" class="w-full" :disabled="disabled" />
        </UFormField>
        <UFormField :label="t('finance.partners.form.country')" name="finance-partner-country-search" class="min-w-0" :error="fieldError('country_id')">
          <div class="grid gap-2">
            <UInput id="finance-partner-country-search" v-model="countrySearch" class="w-full" :disabled="disabled" :aria-label="t('finance.partners.form.countrySearch')" :placeholder="t('finance.partners.form.countrySearch')" icon="i-lucide-search" />
            <UAlert v-if="countriesQuery.error.value" role="alert" color="error" variant="subtle" :title="t('finance.partners.form.countriesError')">
              <template #actions><UButton type="button" color="neutral" variant="outline" size="sm" :disabled="disabled" :label="t('finance.partners.form.retry')" @click="countriesQuery.refetch()" /></template>
            </UAlert>
            <USelect id="finance-partner-country" class="w-full" :model-value="countryId ? String(countryId) : 'none'" :items="countryOptions" :disabled="disabled" @update:model-value="chooseCountry" />
          </div>
        </UFormField>
        <UFormField :label="t('finance.partners.form.state')" name="finance-partner-state" :error="fieldError('state_id')">
          <USelect id="finance-partner-state" class="w-full" :model-value="stateId ? String(stateId) : 'none'" :items="stateOptions" :disabled="disabled || !countryId" @update:model-value="stateId = idOrNull($event)" />
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormActions>
      <span class="me-auto text-xs text-muted">{{ t('finance.partners.form.hint') }}</span>
      <UButton type="button" color="neutral" variant="outline" :to="props.backTo" :label="t('app.cancel')" />
      <UButton type="submit" color="primary" :disabled="disabled" :loading="pending" :label="t(props.partner ? 'app.saveChanges' : 'app.create')" />
    </SharedFormActions>
  </UForm>
</template>
