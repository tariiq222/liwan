<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import type { Customer, CustomerCandidate, CustomerSettings } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { refDebounced } from '@vueuse/core'
import { saveErrorMessage } from '@/utils/formFeedback'
import { customerConflictCandidates, customerFormField, customerPropertyError, type CustomerIdentityField } from '@/composables/customers/customerErrors'
import { shouldResetCustomerDraft, topAlertVisible, useCustomerFormFields, useShownCustomerFields } from '@/composables/customers/customerFormState'
import { emptyCustomerFields, parentPickerOffered, partyKindForm } from '@/composables/customers/customerPartyKind'
import { customerCreateBody, customerHoldsIdentity, customerPatchBody, emptyIdentityDraft, identityDraftOf, type CustomerDraft, type CustomerIdentityDraft } from '@/composables/customers/customerPayload'
import { useCustomerCompanies } from '@/composables/customers/useCustomerCompanies'
import { useCustomerCountries } from '@/composables/customers/useCustomerCountries'
import { useCreateCustomer, useUpdateCustomer } from '@/composables/customers/useCustomers'
import ImageUploadField from '@/components/shared/form/ImageUploadField.vue'
import CustomerConflictStep from './CustomerConflictStep.vue'

// The create and edit form of a customer. The tenant's party kinds decide whether the person/company choice is offered;
// the custom fields come from the settings definition (a new customer) or from the customer itself (an edit).
const props = defineProps<{ customer?: Customer | null; settings: CustomerSettings; backTo: RouteLocationRaw; initialPhone?: string }>()
const emit = defineEmits<{ saved: [customer: Customer]; open: [id: number] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const canManage = computed(() => can('customers.manage'))

const parentId = ref<number | null>(null)
const kind = computed(() => partyKindForm(props.settings.party_kinds, parentId.value !== null))
// What the customer is: the user's choice, else what the party kinds make it, else what an existing customer already is.
const effectiveIsCompany = computed(() => (kind.value.canChoose ? isCompany.value : props.customer ? props.customer.is_company : kind.value.isCompany))
const fields = useShownCustomerFields(() => props.customer?.properties ?? emptyCustomerFields(props.settings.fields), () => props.customer?.id, () => dirty.value)

const name = ref('')
const phone = ref('')
const email = ref('')
const isCompany = ref(false)
// The responsible employee the user chose, null once cleared, undefined while untouched.
const chosenOwnerId = ref<number | null | undefined>(undefined)
const currentOwnerId = computed(() => props.customer?.owner?.user_id ?? null)
const ownerId = computed(() => (chosenOwnerId.value === undefined ? currentOwnerId.value : chosenOwnerId.value))
// What a save sends: nothing while untouched or chosen back (the server refuses to take again one who no longer
// qualifies), and an explicit null for a cleared field, which keeps a parent company's employee from being taken.
const ownerChange = () => (chosenOwnerId.value === currentOwnerId.value && chosenOwnerId.value !== null ? undefined : chosenOwnerId.value)
// An untouched empty field takes the employee of the company the customer is created under or moved to.
const ownerFromParent = computed(() => chosenOwnerId.value === undefined && currentOwnerId.value === null && parentId.value !== null && parentId.value !== (props.customer?.parent?.id ?? null))
const knownOwner = computed(() => props.customer?.owner ? [{ id: props.customer.owner.user_id, name: props.customer.owner.name }] : [])
function chooseOwner(value: number | number[] | null) { chosenOwnerId.value = typeof value === 'number' ? value : null }
const companySearch = ref('')
const companyTerm = refDebounced(companySearch, 250)
const companies = useCustomerCompanies(companyTerm)
const anyCompany = useCustomerCompanies('', 1)
const { changed: customChanged, dirty: customDirty, errors: customErrors, change: changeCustomFields } = useCustomerFormFields(() => fields.value)
// The identity of a commercial party (no parent): the API refuses these inputs on a contact, so the form offers them only while no parent is chosen.
const identity = ref<CustomerIdentityDraft>(emptyIdentityDraft())
// A saved party (no parent yet) that still holds any identity value keeps the section while a parent is chosen: the API refuses to make it a contact until the same request clears them. A contact that already has a parent never offers it: the API refuses every identity key on it, cleared ones included.
const holdsIdentity = computed(() => !props.customer?.parent && customerHoldsIdentity(props.customer))
const identityOffered = computed(() => parentId.value === null || holdsIdentity.value)
const nameError = ref<string>()
watch(name, () => { nameError.value = undefined })

const savedState = ref('')
const logoState = (logo: CustomerIdentityDraft['logo']) => logo.kind === 'set' ? logo.image.data.length : logo.kind
const snapshot = () => JSON.stringify([name.value, phone.value, email.value, isCompany.value, parentId.value, ownerChange() ?? (chosenOwnerId.value === null ? 'cleared' : 'kept'), { ...identity.value, logo: logoState(identity.value.logo) }])
const dirty = computed(() => savedState.value !== snapshot() || customDirty.value)
// A refetch hands the form the same customer again: it must not wipe what the user typed, so the draft is replaced only
// for another customer or while nothing was typed.
let initialised = false
let syncedInitialPhone = ''
watch(() => props.customer, (customer, previous) => {
  if (initialised && !shouldResetCustomerDraft(previous, customer, dirty.value)) return
  initialised = true
  name.value = customer?.name ?? ''
  phone.value = customer ? (customer.phone ?? '') : (props.initialPhone ?? '')
  syncedInitialPhone = customer ? '' : (props.initialPhone ?? '')
  email.value = customer?.email ?? ''
  parentId.value = customer?.parent?.id ?? null
  chosenOwnerId.value = undefined
  isCompany.value = customer ? customer.is_company : kind.value.isCompany
  identity.value = identityDraftOf(customer)
  savedState.value = snapshot()
}, { immediate: true })

watch(() => props.initialPhone, (nextPhone) => {
  if (props.customer || phone.value !== syncedInitialPhone) return
  const next = nextPhone ?? ''
  const wasDirty = dirty.value
  phone.value = next
  syncedInitialPhone = next
  if (!wasDirty) savedState.value = snapshot()
})

const formError = ref<unknown>(null)
const conflict = ref<CustomerCandidate[] | null>(null)
const errorMessage = computed(() => formError.value ? saveErrorMessage(formError.value, t('errors.generic'), t('errors.saveUncertain')) : undefined)
const phoneError = computed(() => (customerFormField(formError.value) === 'phone' ? t('customers.form.invalidPhone') : undefined))
const parentError = computed(() => (customerFormField(formError.value) === 'parent_id' ? t('customers.form.parentRefused') : undefined))
const ownerError = computed(() => (customerFormField(formError.value) === 'owner_id' ? t('customers.form.ownerRefused') : undefined))
const kindError = computed(() => (customerFormField(formError.value) === 'is_company' ? t('customers.form.partyKindNotAllowed') : undefined))
// A refusal that belongs to a field on the form is shown at that field; any other one stays at the top of the form.
const alertVisible = computed(() => topAlertVisible(formError.value, { kind: kind.value.canChoose, parent: parentOffered.value, identity: identityOffered.value }, Object.keys(customErrors.value).length > 0))
const refusedIdentity = computed(() => customerFormField(formError.value))
// The refusal of one identity input, worded by the form, shown at that input.
const identityError = (field: CustomerIdentityField) => refusedIdentity.value === field && identityOffered.value ? t(`customers.form.identityErrors.${field.replace('.', '_')}`) : undefined

// The country list is read by whoever edits customers; if the server refuses it, the saved country stays shown and cannot be changed.
const countries = useCustomerCountries(() => canManage.value && identityOffered.value)
const NO_COUNTRY = 'none'
const countryItems = computed(() => {
  const saved = props.customer?.address.country
  const all = countries.data.value?.items ?? []
  const items = saved && !all.some(country => country.id === saved.id) ? [saved, ...all] : all
  return [{ value: NO_COUNTRY, label: t('customers.form.noCountry') }, ...items.map(country => ({ value: String(country.id), label: country.name }))]
})
// A refused list (403) leaves the saved country shown and the select disabled.
const countryOffered = computed(() => canManage.value || identity.value.countryId !== null)
function chooseCountry(value: unknown) { identity.value.countryId = !value || value === NO_COUNTRY ? null : Number(value) }

const { mutateAsync: create, isPending: creating } = useCreateCustomer()
const { mutateAsync: update, isPending: updating } = useUpdateCustomer()
const pending = computed(() => creating.value || updating.value)
const disabled = computed(() => !canManage.value || !hydrated.value || pending.value)

const draftOf = (): CustomerDraft => ({
  name: name.value,
  phone: phone.value,
  email: email.value,
  isCompany: effectiveIsCompany.value,
  canChoosePartyKind: kind.value.canChoose,
  parentId: parentId.value,
  ownerId: ownerChange(),
  changedFields: customChanged.value,
  identity: identityOffered.value ? identity.value : null,
})

function showFailure(error: unknown) {
  conflict.value = customerConflictCandidates(error)
  formError.value = conflict.value ? null : error
  const property = customerPropertyError(error)
  if (property && error instanceof ApiError) customErrors.value = { [property.key]: error.message }
}

// An edit that changes nothing saves nothing and returns the customer as it is.
async function edit(customer: Customer) {
  const patch = customerPatchBody(customer, draftOf())
  return Object.keys(patch).length ? update({ id: customer.id, patch }) : customer
}

const parentOffered = computed(() => parentPickerOffered({
  kinds: props.settings.party_kinds,
  isCompany: effectiveIsCompany.value,
  creating: !props.customer,
  companiesExist: (anyCompany.data.value?.total ?? 0) > 0,
  parentChosen: parentId.value !== null,
}))
const NO_PARENT = 'none'
// The chosen parent stays on the list while a search narrows it away.
const parentItems = computed(() => {
  const found = new Map<number, string>()
  if (props.customer?.parent) found.set(props.customer.parent.id, props.customer.parent.name)
  for (const company of companies.data.value?.items ?? []) if (company.id !== props.customer?.id) found.set(company.id, company.name)
  return [{ value: NO_PARENT, label: t('customers.form.noParent') }, ...[...found].map(([value, label]) => ({ value: String(value), label }))]
})
function chooseParent(value: unknown) { parentId.value = !value || value === NO_PARENT ? null : Number(value) }
// Moving a saved contact to another company, or out of its company, leaves its old invoices and sales orders with the former one.
const formerParent = computed(() => {
  const saved = props.customer?.parent
  return saved && saved.id !== parentId.value ? saved : null
})
// A detached contact does not keep its company's tax number and registration (the server clears them), so they start empty; going back restores them.
watch(() => formerParent.value !== null && parentId.value === null, (detached) => {
  const { taxNumber, commercialRegistration } = identityDraftOf(detached ? null : props.customer)
  Object.assign(identity.value, { taxNumber, commercialRegistration })
})
// A company has no parent, so choosing "company" lets go of it.
watch(effectiveIsCompany, (company) => { if (company) parentId.value = null })

let submitting = false
async function submit(createNew = false) {
  if (!canManage.value || !hydrated.value || pending.value || submitting) return
  if (!name.value.trim()) {
    nameError.value = t('customers.form.nameRequired')
    await nextTick()
    document.getElementById('customer-name')?.focus()
    return
  }
  submitting = true
  formError.value = null
  conflict.value = null
  customErrors.value = {}
  try {
    const saved = props.customer ? await edit(props.customer) : await create(customerCreateBody(draftOf(), createNew))
    savedState.value = snapshot()
    customDirty.value = false
    emit('saved', saved)
  } catch (error) {
    showFailure(error)
  } finally { submitting = false }
}
function openExisting(id: number) {
  // The typed draft is given up on purpose: the chosen customer already exists.
  savedState.value = snapshot()
  customDirty.value = false
  emit('open', id)
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="{ name, phone }" class="liwan-form" method="post" :loading-auto="false" novalidate @submit="submit(false)">
    <UAlert v-if="alertVisible" role="alert" color="error" variant="subtle" :title="t('customers.form.saveError')" :description="errorMessage" />
    <CustomerConflictStep v-if="conflict" :candidates="conflict" :pending="pending" @open="openExisting" @create-new="submit(true)" @cancel="conflict = null" />
    <SharedFormSection panel :title="t('customers.form.identity')" :description="t('customers.form.identityHint')">
      <div class="liwan-auto-grid [--liwan-auto-grid-min:20rem]">
        <UFormField :label="t('customers.form.name')" name="customer-name" required :error="nameError">
          <UInput id="customer-name" v-model="name" class="w-full" :disabled="disabled" required data-testid="customer-name" />
        </UFormField>
        <UFormField :label="t('customers.form.phone')" name="customer-phone" :error="phoneError" :help="settings.phone_country ? t('customers.form.phoneHint', { country: settings.phone_country.name }) : undefined">
          <UInput id="customer-phone" v-model="phone" dir="ltr" inputmode="tel" class="w-full" :disabled="disabled" placeholder="+966500000000" data-testid="customer-phone" />
        </UFormField>
        <UFormField :label="t('customers.form.email')" name="customer-email">
          <UInput id="customer-email" v-model="email" dir="ltr" type="email" class="w-full" :disabled="disabled" data-testid="customer-email" />
        </UFormField>
        <UFormField :label="t('customers.owner')" name="customer-owner" :error="ownerError" :help="ownerFromParent ? t('customers.form.ownerFromParent') : undefined">
          <div class="flex min-w-0 items-center gap-1">
            <SharedPersonPicker id="customer-owner" :model-value="ownerId" value-key="user_id" :known="knownOwner" :placeholder="t('customers.noOwner')" :disabled="disabled" :aria-label="t('customers.owner')" data-testid="customer-owner" @update:model-value="chooseOwner" />
            <UButton v-if="ownerId !== null || ownerFromParent" type="button" color="neutral" variant="ghost" square icon="i-lucide-x" :disabled="disabled" :aria-label="t('customers.form.removeOwner')" data-testid="customer-owner-clear" @click="chooseOwner(null)" />
          </div>
        </UFormField>
        <UFormField v-if="parentOffered" :label="t('customers.form.parent')" name="customer-parent" :error="parentError" :help="settings.party_kinds === 'companies' && !customer ? t('customers.form.parentCompaniesHint') : t('customers.form.parentHint')">
          <USelectMenu :model-value="parentId === null ? NO_PARENT : String(parentId)" v-model:search-term="companySearch" value-key="value" :items="parentItems" ignore-filter :search-input="{ placeholder: t('customers.form.parentSearch') }" :loading="companies.isFetching.value" :aria-label="t('customers.form.parent')" class="w-full" :disabled="disabled" data-testid="customer-parent" @update:model-value="chooseParent" />
        </UFormField>
        <UFormField v-if="kind.canChoose" :label="t('customers.form.kind')" name="customer-kind" :error="kindError">
          <URadioGroup v-model="isCompany" :items="[{ value: false, label: t('customers.kind.person') }, { value: true, label: t('customers.kind.company') }]" orientation="horizontal" :disabled="disabled" data-testid="customer-kind" />
        </UFormField>
      </div>
      <UAlert v-if="formerParent" color="info" variant="subtle" icon="i-lucide-info" :title="t('customers.form.formerParentKeepsHistory', { name: formerParent.name })" data-testid="customer-former-parent-history" />
    </SharedFormSection>
    <SharedFormSection v-if="identityOffered" panel :title="t('customers.form.company')" :description="t('customers.form.companyHint')">
      <div class="liwan-auto-grid [--liwan-auto-grid-min:20rem]">
        <UFormField :label="t('customers.form.legalName')" name="customer-legal-name" :error="identityError('legal_name')">
          <UInput id="customer-legal-name" v-model="identity.legalName" class="w-full" maxlength="256" :disabled="disabled" data-testid="customer-legal-name" />
        </UFormField>
        <UFormField :label="t('customers.form.externalRef')" name="customer-external-ref" :error="identityError('external_ref')" :help="t('customers.form.externalRefHint')">
          <UInput id="customer-external-ref" v-model="identity.externalRef" dir="ltr" class="w-full" maxlength="64" :disabled="disabled" data-testid="customer-external-ref" />
        </UFormField>
        <UFormField :label="t('customers.form.taxNumber')" name="customer-tax-number" :error="identityError('tax_number')">
          <UInput id="customer-tax-number" v-model="identity.taxNumber" dir="ltr" inputmode="numeric" class="w-full" maxlength="32" :disabled="disabled" data-testid="customer-tax-number" />
        </UFormField>
        <UFormField :label="t('customers.form.commercialRegistration')" name="customer-commercial-registration" :error="identityError('commercial_registration')">
          <UInput id="customer-commercial-registration" v-model="identity.commercialRegistration" dir="ltr" inputmode="numeric" class="w-full" maxlength="32" :disabled="disabled" data-testid="customer-commercial-registration" />
        </UFormField>
        <UFormField :label="t('customers.form.street')" name="customer-street" :error="identityError('address.street')">
          <UInput id="customer-street" v-model="identity.street" class="w-full" maxlength="128" :disabled="disabled" data-testid="customer-street" />
        </UFormField>
        <UFormField :label="t('customers.form.street2')" name="customer-street2" :error="identityError('address.street2')">
          <UInput id="customer-street2" v-model="identity.street2" class="w-full" maxlength="128" :disabled="disabled" data-testid="customer-street2" />
        </UFormField>
        <UFormField :label="t('customers.form.city')" name="customer-city" :error="identityError('address.city')">
          <UInput id="customer-city" v-model="identity.city" class="w-full" maxlength="128" :disabled="disabled" data-testid="customer-city" />
        </UFormField>
        <UFormField :label="t('customers.form.zip')" name="customer-zip" :error="identityError('address.zip')">
          <UInput id="customer-zip" v-model="identity.zip" dir="ltr" class="w-full" maxlength="128" :disabled="disabled" data-testid="customer-zip" />
        </UFormField>
        <UFormField v-if="countryOffered" :label="t('customers.form.country')" name="customer-country" :error="identityError('address.country_id')">
          <USelectMenu :model-value="identity.countryId === null ? NO_COUNTRY : String(identity.countryId)" value-key="value" :items="countryItems" :search-input="{ placeholder: t('customers.form.countrySearch') }" :loading="countries.isFetching.value" :aria-label="t('customers.form.country')" class="w-full" :disabled="disabled || countries.isError.value" data-testid="customer-country" @update:model-value="chooseCountry" />
        </UFormField>
      </div>
      <UAlert v-if="parentId !== null" color="warning" variant="subtle" icon="i-lucide-info" :title="t('customers.form.identityBeforeParent')" data-testid="customer-identity-before-parent" />
      <ImageUploadField v-model="identity.logo" keys="customers.form.logo" :stored="customer?.has_logo ?? false" :disabled="disabled" :error="identityError('logo')" />
    </SharedFormSection>
    <SharedFormSection v-if="fields.length" panel :title="t('customers.form.fields')" :description="t('customers.form.fieldsHint')">
      <dl class="divide-y divide-default">
        <SharedCustomFieldRows v-model:dirty="customDirty" :fields="fields" editable :disabled="disabled" :errors="customErrors" @change="changeCustomFields" />
      </dl>
    </SharedFormSection>
    <SharedFormActions>
      <UButton type="button" color="neutral" variant="outline" :to="props.backTo" :label="t('app.cancel')" />
      <UButton type="submit" color="primary" :disabled="disabled" :loading="pending" :label="t(props.customer ? 'app.saveChanges' : 'app.create')" data-testid="customer-submit" />
    </SharedFormActions>
  </UForm>
</template>
