<script setup lang="ts">
import { normalizeWorkspaceSlug, workspaceSlugSchema } from '@liwan/commercial-contracts'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { failureKey } from '@/composables/useStepUp'
import { useDealBook } from '@/composables/useDealContext'
import { useDealForm } from '@/composables/useDealForm'
import { useVendorAgreements } from '@/composables/useVendorAgreements'
import { useVendorLeads } from '@/composables/useVendorLeads'
import { useVendorSubscriptions } from '@/composables/useVendorSubscriptions'
import { useVendorCatalogVersions } from '@/composables/useVendorCatalogVersions'
import { agreementPath, emptyDealDraft, newAgreementPath, type DealFormField } from '@/utils/vendorAgreements'
import { publishedVersions } from '@/utils/vendorCatalogVersions'
import { isLeadConflict, leadErrorKey } from '@/utils/vendorLeads'
import { ownerOnlyAccess } from '@/utils/ownerOnly'
definePageMeta({ capability: 'vendor.tenants.manage' })
const { t } = useI18n(); const route = useRoute(); const { request } = useVendorApi(); const { can, sharedOnboardingEnabled: sharedEnabled, ready } = useVendorContext()
const hydrated = useHydrated(); const subscriptions = useVendorSubscriptions(); const agreements = useVendorAgreements(); const leads = useVendorLeads()
await ready
const { data: targets, pending, error, refresh } = await useAsyncData('vendor:targets', () => sharedEnabled.value ? Promise.resolve({ items: [], total: 0 }) : request<{ items: { id: string; kind: string }[]; total: number }>('targets'))
const { data: catalog, error: catalogError, refresh: refreshCatalog } = await useVendorCatalogVersions().load(!sharedEnabled.value)
const canSubscribe = computed(() => can('vendor.subscriptions.manage'))
const { data: book, error: bookError, refresh: refreshBook } = await useDealBook(() => sharedEnabled.value && canSubscribe.value)
// A deal opened from a request starts from what the request says, and ties the request to the customer it creates.
const leadId = computed(() => (sharedEnabled.value && typeof route.query.lead === 'string' && can('vendor.leads.manage') ? route.query.lead : null))
const { data: lead, error: leadError, refresh: refreshLead } = await useAsyncData('vendor:new-customer-lead', () => leadId.value ? leads.lead(leadId.value) : Promise.resolve(null))
const published = computed(() => publishedVersions(catalog.value ?? []))
const selectedCatalog = computed(() => published.value.find(item => item.version === form.catalog_version))
const form = reactive({ name: lead.value?.company ?? lead.value?.name ?? '', commercial_mode: 'saas', hosting_model: 'dedicated_managed', inventory_target: '', catalog_version: '', catalog_tier: '', reason: '', admin_name: lead.value?.name ?? '', admin_login: lead.value?.email ?? '', slug: '' })
const typedCustomer = JSON.stringify(form)
// A customer is created before its deal, and a deal needs an applications release: without one the form stops here instead of leaving an empty customer behind.
const release = computed(() => book.value?.releases[0])
const noRelease = computed(() => sharedEnabled.value && canSubscribe.value && Boolean(book.value) && !release.value)
const customerErrors = computed(() => {
  const found: Partial<Record<DealFormField, string>> = {}
  for (const field of ['name', 'admin_name'] as const) if (!form[field].trim()) found[field] = t(`vendor.agreements.invalid.${field}`)
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.admin_login.trim())) found.admin_login = t('vendor.agreements.invalid.admin_login')
  const slug = workspaceSlugSchema.safeParse(form.slug)
  if (!slug.success) found.slug = t(`vendor.commercialErrors.${slug.error.issues.some(issue => issue.message === 'workspace_slug_reserved') ? 'workspace_slug_reserved' : 'workspace_slug_invalid'}`)
  return found
})
const deal = useDealForm({
  initial: { ...emptyDealDraft(), ...(lead.value?.users ? { users: String(lead.value.users) } : {}) }, release: () => release.value, base: () => null,
  own: () => customerErrors.value, ownFields: ['name', 'admin_name', 'admin_login', 'slug'],
})
watch(form, () => { if (deal.refusal.value) deal.refusal.value = null })
const createdCustomer = ref<string | null>(null)
const creationRequestId = ref<string | null>(null)
const leadLinked = ref(false); const leadFailure = ref<string | null>(null)
const summary = ref<{ focus: () => void } | null>(null)
const busy = ref(false); const saveError = ref<unknown>(null); const submitted = ref(false)
const dirty = computed(() => !submitted.value && (JSON.stringify(form) !== typedCustomer || (sharedEnabled.value && deal.dirty.value)))
/** The customer first, then its draft. A retry keeps the customer already created: its fields are locked, and one request id returns the same customer when the answer was lost. */
async function saveDeal() {
  deal.attempted.value = true
  if (!canSubscribe.value || !deal.valid()) { await nextTick(); summary.value?.focus(); return }
  busy.value = true; deal.refusal.value = null; leadFailure.value = null
  try {
    creationRequestId.value ??= crypto.randomUUID()
    createdCustomer.value ??= (await subscriptions.createCustomer({ name: form.name.trim(), admin_name: form.admin_name.trim(), admin_login: form.admin_login.trim(), slug: normalizeWorkspaceSlug(form.slug), request_id: creationRequestId.value })).id
    if (lead.value && !leadLinked.value && !await linkLead(createdCustomer.value)) return
    const created = await agreements.create({ customer_id: createdCustomer.value, terms: deal.terms.value! })
    submitted.value = true
    await navigateTo(agreementPath(createdCustomer.value, created.id))
  } catch (cause) { deal.refuse(cause); await nextTick(); summary.value?.focus() } finally { busy.value = false }
}
/** Ties the request to the new customer. A request someone else changed meanwhile is read again, so the next attempt quotes its new revision. */
async function linkLead(customerId: string): Promise<boolean> {
  try {
    await leads.linkCustomer(lead.value!.id, { revision: lead.value!.revision, customer_id: customerId })
    leadLinked.value = true
    return true
  } catch (cause) {
    leadFailure.value = t(leadErrorKey(cause))
    if (isLeadConflict(cause)) { await refreshLead(); leadLinked.value = lead.value?.customer?.id === customerId }
    return false
  }
}
function fieldError(error: unknown): string {
  const value = error as { data?: { field?: unknown; data?: { field?: unknown } }; field?: unknown; response?: { _data?: { field?: unknown } } } | null
  const field = value?.data?.field ?? value?.data?.data?.field ?? value?.response?._data?.field ?? value?.field
  return failureKey(error, typeof field === 'string' && ['name', 'inventory_target', 'catalog_version', 'catalog_tier', 'reason', 'admin_name', 'admin_login'].includes(field) ? `vendor.errors.field.${field}` : 'vendor.errors.save')
}
watch(() => form.catalog_version, () => { form.catalog_tier = '' })
async function submit() {
  if (!hydrated.value || !can('vendor.tenants.manage') || busy.value) return
  if (sharedEnabled.value) return saveDeal()
  busy.value = true
  saveError.value = null
  try {
    const tenantId = (await request<{ id: string }>('tenants', { method: 'POST', body: { name: form.name, commercial_mode: form.commercial_mode, hosting_model: form.hosting_model, inventory_target: form.inventory_target, catalog_version: form.catalog_version, catalog_tier: form.catalog_tier, reason: form.reason } })).id
    submitted.value = true
    const navigation = await navigateTo(`/tenants/${encodeURIComponent(tenantId)}`)
    if (navigation === false || navigation instanceof Error) submitted.value = false
  } catch (cause) { submitted.value = false; saveError.value = cause }
  finally { busy.value = false }
}
const backTo = computed(() => safeReturnTo(route.query.returnTo, '/customers', ['/customers', '/leads']))
</script>
<template>
  <SharedCreatePanel :size="sharedEnabled ? 'wide' : 'default'" :title="t('vendor.customers.new')" :description="sharedEnabled ? t('vendor.customers.newPage.dealHint') : t('vendor.customers.newPage.legacyDescription')" :back-to="backTo">
    <SharedUnsavedChanges :dirty="dirty" />
    <SharedForbiddenState v-if="!can('vendor.tenants.manage')" />
    <SharedPageState v-else :loading="pending || (!catalog && !catalogError)" :error="error || catalogError || bookError || leadError" @retry="async () => { await refresh(); await refreshCatalog(); await refreshBook(); await refreshLead() }">
      <UAlert v-if="lead?.customer && !createdCustomer" color="info" variant="subtle" icon="i-lucide-info" :title="t('vendor.customers.newPage.leadHasCustomer', { name: lead.customer.name })" data-testid="lead-has-customer">
        <template #description><NuxtLink :to="newAgreementPath(lead.customer.id)" class="font-medium underline">{{ t('vendor.agreements.newTitle') }}</NuxtLink></template>
      </UAlert>
      <form v-else-if="targets && catalog" class="grid gap-(--liwan-gap-section)" :class="{ 'mx-auto max-w-2xl': !sharedEnabled }" :novalidate="sharedEnabled" @submit.prevent="submit">
        <template v-if="sharedEnabled">
          <UAlert v-if="noRelease" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('vendor.customers.newPage.noRelease')" :description="t('vendor.customers.newPage.noReleaseHint')" />
          <VendorOwnerOnlyHint v-if="ownerOnlyAccess('sharedOnboarding', can) === 'partial'" action="sharedOnboarding" />
          <UAlert v-if="leadFailure" color="error" variant="subtle" role="alert" :title="leadFailure" :description="t('vendor.customers.newPage.leadRetry')" data-testid="lead-link-failure" />
          <UAlert v-if="deal.alert.value" color="error" variant="subtle" role="alert" :title="deal.alert.value" data-testid="deal-failure" />
          <SharedErrorSummary ref="summary" :title="t('vendor.agreements.errorSummary')" :errors="deal.summary.value" />
          <SharedFormSection panel :title="t('vendor.customers.newPage.customerTitle')" :description="t(createdCustomer ? 'vendor.customers.newPage.customerCreated' : 'vendor.customers.newPage.customerHint')">
            <div class="grid gap-4 sm:grid-cols-2">
              <SharedFormField name="name" :label="t('vendor.customers.newPage.company')" required :error="deal.errors.value.name" :submitted="deal.attempted.value"><UInput v-model="form.name" maxlength="200" :disabled="!hydrated || busy || Boolean(createdCustomer)" class="w-full" /></SharedFormField>
              <SharedFormField name="slug" :label="t('vendor.customers.newPage.slug')" required :help="t('vendor.customers.newPage.slugHint')" :error="deal.errors.value.slug" :submitted="deal.attempted.value"><UInput v-model="form.slug" maxlength="30" dir="ltr" autocomplete="off" :disabled="!hydrated || busy || Boolean(createdCustomer)" class="w-full" data-testid="deal-slug" /></SharedFormField>
              <SharedFormField name="admin_name" :label="t('vendor.customers.newPage.adminName')" required :error="deal.errors.value.admin_name" :submitted="deal.attempted.value"><UInput v-model="form.admin_name" maxlength="120" autocomplete="off" :disabled="!hydrated || busy || Boolean(createdCustomer)" class="w-full" /></SharedFormField>
              <SharedFormField name="admin_login" :label="t('vendor.customers.newPage.adminLogin')" required :error="deal.errors.value.admin_login" :submitted="deal.attempted.value"><UInput v-model="form.admin_login" type="email" maxlength="100" autocomplete="off" dir="ltr" :disabled="!hydrated || busy || Boolean(createdCustomer)" class="w-full" /></SharedFormField>
            </div>
          </SharedFormSection>
          <template v-if="canSubscribe">
            <VendorDealForm v-model="deal.draft" :release="release" :guide-prices="book?.guidePrices ?? null" :terms="deal.terms.value" :errors="deal.errors.value" :submitted="deal.attempted.value" :disabled="!hydrated || busy" :change="null" />
            <SharedFormSection v-if="deal.terms.value" panel :title="t('vendor.agreements.figures.title')"><VendorAgreementFigures :terms="deal.terms.value" :from="null" :subscription="null" /></SharedFormSection>
          </template>
        </template>
        <template v-else>
          <UAlert v-if="saveError" color="error" variant="subtle" :title="t(fieldError(saveError))" />
          <UAlert color="neutral" variant="subtle" icon="i-lucide-info" :title="t('vendor.customers.newPage.legacyTitle')" :description="t('vendor.customers.newPage.legacyHint')" />
          <UAlert v-if="!published.length" color="neutral" variant="subtle" :title="t('vendor.tenants.noPublishedCatalog')" />
          <SharedFormSection panel :title="t('vendor.customers.newPage.nameTitle')">
            <UFormField :label="t('vendor.tenants.fields.name')" required><UInput v-model="form.name" required maxlength="200" class="w-full" /></UFormField>
          </SharedFormSection>
          <SharedFormSection panel :title="t('vendor.customers.newPage.hostingTitle')">
            <div class="grid gap-4">
              <div class="grid gap-4 sm:grid-cols-2">
                <UFormField :label="t('vendor.tenants.fields.mode')" required><USelect v-model="form.commercial_mode" :items="[{ label: t('vendor.mode.saas'), value: 'saas' }, { label: t('vendor.mode.nonSaas'), value: 'non_saas' }]" class="w-full" /></UFormField>
                <UFormField :label="t('vendor.tenants.fields.hosting')" required><USelect v-model="form.hosting_model" :items="[{ label: t('vendor.hosting.dedicatedManaged'), value: 'dedicated_managed' }, { label: t('vendor.hosting.customerHosted'), value: 'customer_hosted' }]" class="w-full" /></UFormField>
              </div>
              <UFormField :label="t('vendor.tenants.fields.target')" required :help="t('vendor.tenants.targetHelp')"><USelect v-model="form.inventory_target" :items="targets.items.map(item => ({ label: `${item.id} · ${t(`vendor.targetKind.${item.kind}`)}`, value: item.id }))" required class="w-full" /><p v-if="!targets.items.length" class="mt-1 text-xs text-muted">{{ t('vendor.tenants.noTargets') }}</p></UFormField>
            </div>
          </SharedFormSection>
          <SharedFormSection panel :title="t('vendor.customers.newPage.catalogTitle')">
            <div class="grid gap-4">
              <div class="grid gap-4 sm:grid-cols-2">
                <UFormField :label="t('vendor.tenants.fields.catalogVersion')" required><USelect v-model="form.catalog_version" :items="published.map(item => ({ label: item.version, value: item.version }))" required class="w-full" /></UFormField>
                <UFormField :label="t('vendor.tenants.fields.catalogTier')" required><USelect v-model="form.catalog_tier" :items="(selectedCatalog?.solution.tiers ?? []).map(tier => ({ label: `${tier.name} · ${t(`vendor.catalog.tiers.${tier.id}`, tier.id)}`, value: tier.id }))" required :disabled="!form.catalog_version" class="w-full" /></UFormField>
              </div>
              <UFormField :label="t('vendor.tenants.fields.reason')" required><UTextarea v-model="form.reason" required maxlength="1000" class="w-full" /></UFormField>
            </div>
          </SharedFormSection>
        </template>
        <SharedFormActions>
          <UButton type="submit" :icon="sharedEnabled ? 'i-lucide-save' : 'i-lucide-plus'" :loading="busy" :disabled="!hydrated || busy || noRelease || (sharedEnabled && !canSubscribe)" data-testid="customer-submit">{{ t(sharedEnabled ? 'vendor.agreements.saveDraft' : 'vendor.customers.new') }}</UButton>
          <UButton :to="backTo" color="neutral" variant="outline">{{ t('app.cancel') }}</UButton>
        </SharedFormActions>
      </form>
    </SharedPageState>
  </SharedCreatePanel>
</template>
