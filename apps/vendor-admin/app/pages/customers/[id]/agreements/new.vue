<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { useVendorAgreements } from '@/composables/useVendorAgreements'
import { useDealContext } from '@/composables/useDealContext'
import { useDealForm } from '@/composables/useDealForm'
import { agreementPath, changeDraft, emptyDealDraft, openAgreement } from '@/utils/vendorAgreements'
definePageMeta({ capability: 'vendor.subscriptions.manage' })
const { t } = useI18n(); const route = useRoute(); const { can } = useVendorContext(); const hydrated = useHydrated(); const api = useVendorAgreements()
const id = computed(() => String(route.params.id))
const { data: deal, error, pending, refresh, release, base } = await useDealContext(id, () => 'new')
const open = computed(() => (deal.value ? openAgreement(deal.value.agreements) : undefined))
const backTo = computed(() => safeReturnTo(route.query.returnTo, `/customers/${encodeURIComponent(id.value)}?tab=subscription`, ['/customers', '/leads']))
// The customer without a workspace gets one from this deal, which also needs the tenants grant; the control plane refuses it otherwise.
const allowed = computed(() => can('vendor.subscriptions.manage') && (!deal.value || Boolean(deal.value.customer.tenant_id) || can('vendor.tenants.manage')))
const initial = base.value ? changeDraft(base.value) : emptyDealDraft()
const form = useDealForm({ initial, release: () => release.value, base: () => base.value })
const busy = ref(false); const submitted = ref(false); const summary = ref<{ focus: () => void } | null>(null)
async function save() {
  if (!hydrated.value || busy.value) return
  form.attempted.value = true
  if (!form.valid()) { await nextTick(); summary.value?.focus(); return }
  busy.value = true; form.refusal.value = null
  try {
    const created = await api.create({ customer_id: id.value, terms: form.terms.value! })
    submitted.value = true
    await navigateTo({ path: agreementPath(id.value, created.id), query: route.query.returnTo ? { returnTo: route.query.returnTo } : {} })
  } catch (cause) { form.refuse(cause); await nextTick(); summary.value?.focus() } finally { busy.value = false }
}
</script>
<template>
  <SharedCreatePanel size="wide" :title="t(base ? 'vendor.agreements.changeTitle' : 'vendor.agreements.newTitle')" :description="deal?.customer.name" :back-to="backTo">
    <SharedUnsavedChanges :dirty="form.dirty.value && !submitted" />
    <SharedForbiddenState v-if="!allowed" />
    <SharedPageState v-else :loading="pending && !deal" :error="error" @retry="refresh">
      <UAlert v-if="deal && open" color="info" variant="subtle" icon="i-lucide-info" :title="t('vendor.agreements.openExists')" data-testid="deal-open-exists">
        <template #description><NuxtLink :to="agreementPath(id, open.id)" class="font-medium underline">{{ t('vendor.agreements.openExistsLink') }}</NuxtLink></template>
      </UAlert>
      <form v-else-if="deal" class="grid gap-(--liwan-gap-section)" novalidate data-testid="deal-form" @submit.prevent="save">
        <UAlert v-if="!release" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('vendor.customers.newPage.noRelease')" :description="t('vendor.customers.newPage.noReleaseHint')" />
        <UAlert v-if="form.alert.value" color="error" variant="subtle" role="alert" :title="form.alert.value" data-testid="deal-failure" />
        <SharedErrorSummary ref="summary" :title="t('vendor.agreements.errorSummary')" :errors="form.summary.value" />
        <VendorDealForm v-model="form.draft" :release="release" :guide-prices="deal.guidePrices" :terms="form.terms.value" :errors="form.errors.value" :submitted="form.attempted.value" :disabled="!hydrated || busy" :change="base" />
        <SharedFormSection v-if="form.terms.value" panel :title="t('vendor.agreements.figures.title')"><VendorAgreementFigures :terms="form.terms.value" :from="base?.terms ?? null" :subscription="deal.subscription" /></SharedFormSection>
        <SharedFormActions>
          <UButton type="submit" icon="i-lucide-save" :loading="busy" :disabled="!hydrated || busy || !release" data-testid="deal-save">{{ t('vendor.agreements.saveDraft') }}</UButton>
          <UButton :to="backTo" color="neutral" variant="outline">{{ t('app.cancel') }}</UButton>
        </SharedFormActions>
      </form>
    </SharedPageState>
  </SharedCreatePanel>
</template>
