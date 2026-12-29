<script setup lang="ts">
import type { Cadence } from '@liwan/commercial-contracts'
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import type SharedActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { cadenceKey, commercialErrorKey } from '@/utils/vendorCommercial'
import { failureKey } from '@/composables/useStepUp'
import { cadenceLabel, formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { planRequestBody, planTenantCustomerBody, planTenantQuoteBody } from '@/utils/vendorTenantPlan'
import { orderOutcomeUnknown } from '@/utils/vendorSubscriptions'
import { useVendorSubscriptions } from '@/composables/useVendorSubscriptions'
import { useVendorCommercial } from '@/composables/useVendorCommercial'
import { useVendorCatalogVersions } from '@/composables/useVendorCatalogVersions'
import { publishedVersions } from '@/utils/vendorCatalogVersions'
import { ownerOnlyAccess } from '@/utils/ownerOnly'

definePageMeta({ capability: 'vendor.tenants.manage' })
type CustomerStep = 'customer' | 'plan' | 'hosting' | 'catalog'

const { t, locale } = useI18n(); const route = useRoute(); const { request } = useVendorApi(); const { can, sharedOnboardingEnabled: sharedEnabled, ready } = useVendorContext()
const hydrated = useHydrated(); const subscriptions = useVendorSubscriptions(); const commercial = useVendorCommercial()
await ready
const { data: targets, pending, error, refresh } = await useAsyncData('vendor:targets', () => sharedEnabled.value ? Promise.resolve({ items: [], total: 0 }) : request<{ items: { id: string; kind: string }[]; total: number }>('targets'))
const { data: catalog, error: catalogError, refresh: refreshCatalog } = await useVendorCatalogVersions().load(!sharedEnabled.value)
const { data: plans, error: plansError, refresh: refreshPlans } = await useAsyncData('vendor:tenant-plans', () => sharedEnabled.value ? commercial.listPlans({ status: 'published', limit: 200 }).then(r => r.items) : Promise.resolve([]))
// A customer is created before its first quote, and a quote needs a catalog release: without one the form stops here
// instead of leaving an empty customer behind.
const { data: releases } = await useAsyncData('vendor:catalog-releases', () => sharedEnabled.value ? commercial.releases() : Promise.resolve(null))
const noRelease = computed(() => sharedEnabled.value && releases.value !== null && releases.value !== undefined && releases.value.length === 0)
const published = computed(() => publishedVersions(catalog.value ?? []))
const selectedCatalog = computed(() => published.value.find(item => item.version === form.catalog_version))
const form = reactive({ name: '', commercial_mode: 'saas', hosting_model: 'dedicated_managed', inventory_target: '', catalog_version: '', catalog_tier: '', reason: '', admin_name: '', admin_login: '', plan_revision_id: '', cadence: '', onboarding: false })
// A vendor-added customer never starts a trial (release 1, owner decision 2026-11-06): the console places a paid first
// order the vendor collects by bank transfer or a payment link, or a free order when the plan's total is zero. A plan
// that offers a trial is therefore not offered here: its trial would be the only thing the vendor could start.
// A plan made for one customer is not offered to a customer that does not exist yet.
const startablePlans = computed(() => (plans.value ?? []).filter(p => p.trial_days === 0 && p.audience.kind === 'public'))
const selectedPlan = computed(() => startablePlans.value.find(p => p.id === form.plan_revision_id))
const cadenceItems = computed(() => (selectedPlan.value?.prices ?? []).map(p => ({ label: cadenceLabel(p.cadence, t), value: cadenceKey(p.cadence) })))
const selectedCadence = computed<Cadence | undefined>(() => selectedPlan.value?.prices.find(p => cadenceKey(p.cadence) === form.cadence)?.cadence)
const selectedPrice = computed(() => selectedPlan.value?.prices.find(p => cadenceKey(p.cadence) === form.cadence)?.amount)
const canSubscribe = computed(() => can('vendor.subscriptions.manage'))
const createdCustomer = ref<string | null>(null)
const creationRequestId = ref<string | null>(null)
// One quote and one idempotency key per intended order: a retry after a lost answer returns the order already placed
// instead of quoting and ordering again. Changing the plan, cadence or onboarding line is a different order.
const heldOrder = ref<{ signature: string; quoteId: string; idempotencyKey: string } | null>(null)
const busy = ref(false); const saveError = ref<unknown>(null); const submitted = ref(false)
const dirty = computed(() => !submitted.value && Boolean(form.admin_name.trim() || form.admin_login.trim() || form.name.trim() || form.inventory_target || form.catalog_version || form.catalog_tier || form.plan_revision_id || form.reason.trim() || form.commercial_mode !== 'saas' || form.hosting_model !== 'dedicated_managed'))

const step = ref<CustomerStep>('customer')
const modalRef = ref<InstanceType<typeof SharedActionModal> | null>(null)
const customerAttempted = ref(false)
const planAttempted = ref(false)
const hostingAttempted = ref(false)
const catalogAttempted = ref(false)

const modalStep = computed<string>({
  get: () => step.value,
  set: (next) => {
    if (next === 'customer' || next === 'plan' || next === 'hosting' || next === 'catalog') step.value = next
  },
})

const lastStep = computed<CustomerStep>(() => (sharedEnabled.value ? 'plan' : 'catalog'))
const showSteps = computed(() => can('vendor.tenants.manage') && Boolean(targets.value && catalog.value && plans.value))

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
const nameFieldError = computed(() => (customerAttempted.value && !form.name.trim() ? t('vendor.errors.field.name') : undefined))
const adminNameFieldError = computed(() => (customerAttempted.value && sharedEnabled.value && !form.admin_name.trim() ? t('vendor.errors.field.admin_name') : undefined))
const adminLoginFieldError = computed(() => (customerAttempted.value && sharedEnabled.value && !EMAIL_RE.test(form.admin_login.trim()) ? t('vendor.errors.field.admin_login') : undefined))
const planFieldError = computed(() => (planAttempted.value && sharedEnabled.value && !selectedPlan.value ? t('vendor.errors.field.plan_revision_id') : undefined))
const cadenceFieldError = computed(() => (planAttempted.value && sharedEnabled.value && selectedPlan.value && !selectedCadence.value ? t('vendor.errors.field.cadence') : undefined))
const targetFieldError = computed(() => (hostingAttempted.value && !sharedEnabled.value && !form.inventory_target ? t('vendor.errors.field.inventory_target') : undefined))
const catalogVersionFieldError = computed(() => (catalogAttempted.value && !sharedEnabled.value && !form.catalog_version ? t('vendor.errors.field.catalog_version') : undefined))
const catalogTierFieldError = computed(() => (catalogAttempted.value && !sharedEnabled.value && !form.catalog_tier ? t('vendor.errors.field.catalog_tier') : undefined))
const reasonFieldError = computed(() => (catalogAttempted.value && !sharedEnabled.value && !form.reason.trim() ? t('vendor.errors.field.reason') : undefined))

function errorFieldName(cause: unknown): string | undefined {
  const value = cause as { data?: { field?: unknown; data?: { field?: unknown } }; field?: unknown; response?: { _data?: { field?: unknown } } } | null
  const field = value?.data?.field ?? value?.data?.data?.field ?? value?.response?._data?.field ?? value?.field
  return typeof field === 'string' ? field : undefined
}

function fieldError(error: unknown): string {
  const field = errorFieldName(error)
  return failureKey(error, typeof field === 'string' && ['name', 'inventory_target', 'catalog_version', 'catalog_tier', 'reason', 'admin_name', 'admin_login'].includes(field) ? `vendor.errors.field.${field}` : 'vendor.errors.save')
}

function stepForServerField(field: string | undefined): CustomerStep | null {
  if (!field) return null
  if (sharedEnabled.value) {
    if ((field === 'name' || field === 'admin_name' || field === 'admin_login') && !createdCustomer.value) return 'customer'
    if (field === 'plan_revision_id' || field === 'cadence' || field === 'onboarding') return 'plan'
    return null
  }
  if (field === 'name') return 'customer'
  if (field === 'commercial_mode' || field === 'hosting_model' || field === 'inventory_target') return 'hosting'
  if (field === 'catalog_version' || field === 'catalog_tier' || field === 'reason') return 'catalog'
  return null
}

function jumpToErrorStep(target: CustomerStep) {
  step.value = target
  modalRef.value?.clearError()
  modalRef.value?.jumpToStep(target, { markAsError: true })
}

function validateStep(target: CustomerStep): boolean {
  if (target === 'customer') {
    customerAttempted.value = true
    if (!form.name.trim()) return false
    if (sharedEnabled.value) return Boolean(form.admin_name.trim() && EMAIL_RE.test(form.admin_login.trim()))
    return true
  }
  if (target === 'plan') {
    planAttempted.value = true
    if (!validateStep('customer')) {
      jumpToErrorStep('customer')
      return false
    }
    return Boolean(!noRelease.value && canSubscribe.value && selectedPlan.value && selectedCadence.value)
  }
  if (target === 'hosting') {
    hostingAttempted.value = true
    return Boolean(form.commercial_mode && form.hosting_model && form.inventory_target)
  }
  catalogAttempted.value = true
  if (!validateStep('customer')) {
    jumpToErrorStep('customer')
    return false
  }
  if (!validateStep('hosting')) {
    jumpToErrorStep('hosting')
    return false
  }
  return Boolean(form.catalog_version && form.catalog_tier && form.reason.trim())
}

const steps = computed<ActionStep[]>(() => (
  sharedEnabled.value
    ? [
        { id: 'customer', title: t('vendor.customers.newPage.customerTitle'), icon: 'i-lucide-building-2', validate: () => validateStep('customer') },
        { id: 'plan', title: t('vendor.customers.newPage.planTitle'), icon: 'i-lucide-credit-card', validate: () => validateStep('plan') },
      ]
    : [
        { id: 'customer', title: t('vendor.customers.newPage.nameTitle'), icon: 'i-lucide-building-2', validate: () => validateStep('customer') },
        { id: 'hosting', title: t('vendor.customers.newPage.hostingTitle'), icon: 'i-lucide-server', validate: () => validateStep('hosting') },
        { id: 'catalog', title: t('vendor.customers.newPage.catalogTitle'), icon: 'i-lucide-layers', validate: () => validateStep('catalog') },
      ]
))

watch(() => form.catalog_version, () => { form.catalog_tier = '' })
watch(() => form.plan_revision_id, () => { form.cadence = '' })
async function submit() {
  if (!hydrated.value || !can('vendor.tenants.manage') || busy.value) return
  if (!validateStep(lastStep.value)) return
  busy.value = true
  saveError.value = null
  try {
    if (sharedEnabled.value) {
      if (!canSubscribe.value || !selectedPlan.value || !selectedCadence.value) return
      // A retry after a failed quote or order reuses the customer instead of creating a duplicate;
      // the identity fields are locked once it exists so the reused customer never diverges from the form.
      // The server also deduplicates: one request id per submission returns the same customer on a lost response.
      creationRequestId.value ??= crypto.randomUUID()
      createdCustomer.value ??= (await subscriptions.createCustomer(planTenantCustomerBody(form, creationRequestId.value))).id
      // Always a real first order: free when the plan's total is zero, paid (collected by bank transfer or a payment
      // link) otherwise. No trial path: a vendor-added customer starts on a package.
      const signature = JSON.stringify([selectedPlan.value.id, form.cadence, form.onboarding])
      if (heldOrder.value?.signature !== signature) {
        const quote = await subscriptions.changeQuote({ ...planTenantQuoteBody(createdCustomer.value, selectedPlan.value, selectedCadence.value), ...(form.onboarding ? { onboarding: true } : {}) })
        heldOrder.value = { signature, quoteId: quote.id, idempotencyKey: crypto.randomUUID() }
      }
      try {
        await subscriptions.placeOrder({ quote_id: heldOrder.value.quoteId, expected_subscription_revision: 0, idempotency_key: heldOrder.value.idempotencyKey })
      } catch (cause) {
        if (!orderOutcomeUnknown(cause)) heldOrder.value = null
        throw cause
      }
      submitted.value = true
      await navigateTo(`/customers/${encodeURIComponent(createdCustomer.value)}`)
      return
    }
    const tenantId = (await request<{ id: string }>('tenants', { method: 'POST', body: { name: form.name, commercial_mode: form.commercial_mode, hosting_model: form.hosting_model, inventory_target: form.inventory_target, catalog_version: form.catalog_version, catalog_tier: form.catalog_tier, reason: form.reason } })).id
    submitted.value = true
    const navigation = await navigateTo(`/tenants/${encodeURIComponent(tenantId)}`)
    if (navigation === false || navigation instanceof Error) submitted.value = false
  } catch (cause) {
    submitted.value = false
    saveError.value = cause
    const targetStep = stepForServerField(errorFieldName(cause))
    if (targetStep) jumpToErrorStep(targetStep)
  } finally {
    busy.value = false
  }
}

function onFormSubmit() {
  if (!hydrated.value || busy.value) return
  if (step.value !== lastStep.value) {
    modalRef.value?.next()
    return
  }
  return submit()
}

const errorKey = computed(() => (saveError.value ? (sharedEnabled.value ? commercialErrorKey(saveError.value) : fieldError(saveError.value)) : ''))
const backTo = computed(() => safeReturnTo(route.query.returnTo, '/customers', ['/customers']))
</script>
<template>
  <SharedActionModal
    ref="modalRef"
    v-model:step="modalStep"
    :title="t('vendor.customers.new')"
    :description="sharedEnabled ? t('vendor.tenants.plan.hint') : t('vendor.customers.newPage.legacyDescription')"
    :back-to="backTo"
    :steps="showSteps ? steps : undefined"
    :pending="busy"
    size="xl"
  >
    <SharedUnsavedChanges :dirty="dirty" />
    <SharedForbiddenState v-if="!can('vendor.tenants.manage')" />
    <SharedPageState v-else :loading="pending || (!catalog && !catalogError) || (!plans && !plansError)" :error="error || catalogError || plansError" @retry="async () => { await refresh(); await refreshCatalog(); await refreshPlans() }">
      <form v-if="targets && catalog && plans" class="mx-auto grid max-w-2xl gap-(--liwan-gap-section)" novalidate data-testid="vendor-customer-form" @submit.prevent="onFormSubmit">
        <UAlert v-if="noRelease" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('vendor.customers.newPage.noRelease')" :description="t('vendor.customers.newPage.noReleaseHint')" />
        <VendorOwnerOnlyHint v-if="sharedEnabled && ownerOnlyAccess('sharedOnboarding', can) === 'partial'" action="sharedOnboarding" />
        <UAlert v-if="saveError" role="alert" color="error" variant="subtle" :title="t(errorKey)" data-testid="vendor-customer-error" />
        <template v-if="sharedEnabled">
          <div v-show="step === 'customer'" data-testid="vendor-customer-step-customer">
            <SharedFormSection panel :title="t('vendor.customers.newPage.customerTitle')" :description="t('vendor.customers.newPage.customerHint')">
              <div class="grid gap-4">
                <UFormField :label="t('vendor.tenants.fields.name')" required :error="nameFieldError"><UInput v-model="form.name" required maxlength="200" :disabled="Boolean(createdCustomer)" class="w-full" data-testid="vendor-customer-name" /></UFormField>
                <div class="grid gap-4 sm:grid-cols-2">
                  <UFormField :label="t('vendor.tenants.fields.adminName')" required :error="adminNameFieldError"><UInput v-model="form.admin_name" required :disabled="Boolean(createdCustomer)" maxlength="120" autocomplete="name" class="w-full" data-testid="vendor-customer-admin-name" /></UFormField>
                  <UFormField :label="t('vendor.tenants.fields.adminLogin')" required :error="adminLoginFieldError"><UInput v-model="form.admin_login" required :disabled="Boolean(createdCustomer)" type="email" maxlength="100" autocomplete="username" dir="ltr" class="w-full" data-testid="vendor-customer-admin-login" /></UFormField>
                </div>
              </div>
            </SharedFormSection>
          </div>
          <div v-show="step === 'plan'" data-testid="vendor-customer-step-plan">
            <SharedFormSection panel :title="t('vendor.customers.newPage.planTitle')" :description="t('vendor.customers.newPage.planHint')">
              <div class="grid gap-4">
                <UAlert v-if="!canSubscribe" color="warning" variant="subtle" :title="t('vendor.tenants.plan.forbidden')" />
                <!-- Published plans that no vendor-added customer can start on: trials, or a plan made for one customer. -->
                <UAlert v-else-if="!startablePlans.length && (plans?.length ?? 0) > 0" color="neutral" variant="subtle" :title="t('vendor.tenants.plan.noneStartable')">
                  <template #description><p>{{ t('vendor.tenants.plan.noneStartableHint') }}</p><p class="mt-1"><NuxtLink to="/plans" class="font-medium text-primary hover:underline">{{ t('vendor.tenants.plan.viewPlans') }}</NuxtLink></p></template>
                </UAlert>
                <UAlert v-else-if="!startablePlans.length" color="neutral" variant="subtle" :title="t('vendor.tenants.plan.none')" />
                <div class="grid gap-4 sm:grid-cols-2">
                  <UFormField :label="t('vendor.tenants.plan.field')" required :error="planFieldError"><USelect v-model="form.plan_revision_id" :items="startablePlans.map(p => ({ label: p.name, value: p.id }))" :disabled="!hydrated || busy || !canSubscribe" class="w-full" data-testid="vendor-customer-plan" /></UFormField>
                  <UFormField :label="t('vendor.tenants.plan.cadence')" required :error="cadenceFieldError"><USelect v-model="form.cadence" :items="cadenceItems" :disabled="!hydrated || busy || !selectedPlan" class="w-full" data-testid="vendor-customer-cadence" /></UFormField>
                </div>
                <p v-if="selectedPrice" class="rounded-control bg-elevated p-3 text-sm" data-testid="plan-price">{{ t('vendor.customers.newPage.price') }}: <bdi dir="ltr" class="font-semibold tabular-nums">{{ formatCommercialMoney(selectedPrice, locale) }}</bdi></p>
                <!-- A9: the assisted onboarding is an optional one-time line on this first invoice, never on a renewal. -->
                <UCheckbox v-model="form.onboarding" :label="t('vendor.customers.newPage.onboarding')" :help="t('vendor.customers.newPage.onboardingHint')" :disabled="!hydrated || busy || !canSubscribe" data-testid="onboarding-choice" />
              </div>
            </SharedFormSection>
          </div>
        </template>
        <template v-else>
          <UAlert color="neutral" variant="subtle" icon="i-lucide-info" :title="t('vendor.customers.newPage.legacyTitle')" :description="t('vendor.customers.newPage.legacyHint')" />
          <UAlert v-if="!published.length" color="neutral" variant="subtle" :title="t('vendor.tenants.noPublishedCatalog')" />
          <div v-show="step === 'customer'" data-testid="vendor-customer-step-customer">
            <SharedFormSection panel :title="t('vendor.customers.newPage.nameTitle')">
              <UFormField :label="t('vendor.tenants.fields.name')" required :error="nameFieldError"><UInput v-model="form.name" required maxlength="200" class="w-full" data-testid="vendor-customer-name" /></UFormField>
            </SharedFormSection>
          </div>
          <div v-show="step === 'hosting'" data-testid="vendor-customer-step-hosting">
            <SharedFormSection panel :title="t('vendor.customers.newPage.hostingTitle')">
              <div class="grid gap-4">
                <div class="grid gap-4 sm:grid-cols-2">
                  <UFormField :label="t('vendor.tenants.fields.mode')" required><USelect v-model="form.commercial_mode" :items="[{ label: t('vendor.mode.saas'), value: 'saas' }, { label: t('vendor.mode.nonSaas'), value: 'non_saas' }]" class="w-full" /></UFormField>
                  <UFormField :label="t('vendor.tenants.fields.hosting')" required><USelect v-model="form.hosting_model" :items="[{ label: t('vendor.hosting.dedicatedManaged'), value: 'dedicated_managed' }, { label: t('vendor.hosting.customerHosted'), value: 'customer_hosted' }]" class="w-full" /></UFormField>
                </div>
                <UFormField :label="t('vendor.tenants.fields.target')" required :help="t('vendor.tenants.targetHelp')" :error="targetFieldError"><USelect v-model="form.inventory_target" :items="targets.items.map(item => ({ label: `${item.id} · ${t(`vendor.targetKind.${item.kind}`)}`, value: item.id }))" required class="w-full" /><p v-if="!targets.items.length" class="mt-1 text-xs text-muted">{{ t('vendor.tenants.noTargets') }}</p></UFormField>
              </div>
            </SharedFormSection>
          </div>
          <div v-show="step === 'catalog'" data-testid="vendor-customer-step-catalog">
            <SharedFormSection panel :title="t('vendor.customers.newPage.catalogTitle')">
              <div class="grid gap-4">
                <div class="grid gap-4 sm:grid-cols-2">
                  <UFormField :label="t('vendor.tenants.fields.catalogVersion')" required :error="catalogVersionFieldError"><USelect v-model="form.catalog_version" :items="published.map(item => ({ label: item.version, value: item.version }))" required class="w-full" /></UFormField>
                  <UFormField :label="t('vendor.tenants.fields.catalogTier')" required :error="catalogTierFieldError"><USelect v-model="form.catalog_tier" :items="(selectedCatalog?.solution.tiers ?? []).map(tier => ({ label: `${tier.name} · ${t(`vendor.catalog.tiers.${tier.id}`, tier.id)}`, value: tier.id }))" required :disabled="!form.catalog_version" class="w-full" /></UFormField>
                </div>
                <UFormField :label="t('vendor.tenants.fields.reason')" required :error="reasonFieldError"><UTextarea v-model="form.reason" required maxlength="1000" class="w-full" /></UFormField>
              </div>
            </SharedFormSection>
          </div>
        </template>
        <SharedFormActions>
          <div class="flex flex-wrap items-center gap-2">
            <UButton
              v-if="step === 'customer'"
              :to="backTo"
              color="neutral"
              variant="outline"
              :disabled="!hydrated || busy"
              :label="t('app.cancel')"
              data-testid="vendor-customer-cancel"
            />
            <template v-else>
              <UButton
                type="button"
                color="neutral"
                variant="outline"
                icon="i-lucide-arrow-left"
                :ui="{ leadingIcon: 'rtl:rotate-180' }"
                :disabled="!hydrated || busy"
                :label="t('states.previous')"
                data-testid="vendor-customer-prev"
                @click="modalRef?.prev()"
              />
              <UButton
                :to="backTo"
                color="neutral"
                variant="ghost"
                :disabled="!hydrated || busy"
                :label="t('app.cancel')"
                data-testid="vendor-customer-cancel"
              />
            </template>
          </div>
          <div class="ms-auto flex flex-wrap items-center gap-2">
            <UButton
              v-if="step !== lastStep"
              type="submit"
              color="primary"
              trailing-icon="i-lucide-arrow-right"
              :ui="{ trailingIcon: 'rtl:rotate-180' }"
              :disabled="!hydrated || busy || noRelease"
              :label="t('states.next')"
              data-testid="vendor-customer-next"
            />
            <UButton
              v-else
              type="submit"
              color="primary"
              icon="i-lucide-plus"
              :loading="busy"
              :disabled="!hydrated || busy || noRelease || (sharedEnabled && (!canSubscribe || !selectedCadence))"
              data-testid="vendor-customer-submit"
            >
              {{ t('vendor.customers.new') }}
            </UButton>
          </div>
        </SharedFormActions>
      </form>
    </SharedPageState>
  </SharedActionModal>
</template>
