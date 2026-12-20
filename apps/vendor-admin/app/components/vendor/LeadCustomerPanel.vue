<script setup lang="ts">
import type { LeadDetail } from '@liwan/commercial-contracts'
import { newAgreementPath } from '@/utils/vendorAgreements'
import { isLeadConflict, leadErrorKey } from '@/utils/vendorLeads'
import { useVendorLeads } from '@/composables/useVendorLeads'
import { useVendorSubscriptions } from '@/composables/useVendorSubscriptions'

// The customer a lead is tied to. A tenant's request already has one; a website lead gets one here, an existing customer or a new one,
// by the tenants grant. The control plane refuses a lead that already has a customer, so this form never replaces one.
const props = defineProps<{ lead: LeadDetail }>()
const emit = defineEmits<{ linked: [lead: LeadDetail]; conflict: [] }>()
const { t } = useI18n(); const hydrated = useHydrated(); const { can, sharedOnboardingEnabled } = useVendorContext()
const leads = useVendorLeads(); const clients = useVendorSubscriptions()

const mode = ref<'new' | 'existing'>('new')
const form = reactive({ name: props.lead.company ?? props.lead.name, admin_name: props.lead.name, admin_login: props.lead.email })
const existingId = ref('')
const search = ref('')
const query = refDebounced(search, 250)
// Not awaited: nothing is searched until the person picks "existing customer".
const { data: found, execute: searchClients } = useAsyncData(`vendor:lead-customers:${props.lead.id}`, () => clients.listClients({ q: query.value.trim() || undefined }), { watch: [query], immediate: false })
const existingItems = computed(() => (found.value?.items ?? []).flatMap(c => (c.customer_id ? [{ value: c.customer_id, label: c.name }] : [])))
const modeItems = computed(() => (['new', 'existing'] as const).map(value => ({ value, label: t(`vendor.leads.customer.mode.${value}`) })))
const ready = computed(() => (mode.value === 'new' ? Boolean(form.name.trim()) : Boolean(existingId.value)))

const busy = ref(false)
const failure = ref<string | null>(null)
async function submit() {
  if (!hydrated.value || busy.value || !ready.value) return
  busy.value = true; failure.value = null
  const { revision } = props.lead
  const name = form.name.trim(), adminName = form.admin_name.trim(), adminLogin = form.admin_login.trim()
  try {
    const linked = await leads.linkCustomer(props.lead.id, mode.value === 'existing'
      ? { revision, customer_id: existingId.value }
      : { revision, customer: { name, ...(adminName ? { admin_name: adminName } : {}), ...(adminLogin ? { admin_login: adminLogin } : {}) } })
    emit('linked', linked)
  } catch (cause) {
    failure.value = leadErrorKey(cause)
    if (isLeadConflict(cause)) emit('conflict')
  } finally { busy.value = false }
}
</script>
<template>
<SharedRecordSection :title="t('vendor.leads.customer.title')">
  <div v-if="lead.customer" class="space-y-2 text-sm" data-testid="lead-customer">
    <NuxtLink :to="`/customers/${encodeURIComponent(lead.customer.id)}`" dir="auto" class="font-medium hover:underline" data-testid="lead-customer-link">{{ lead.customer.name }}</NuxtLink>
    <p><NuxtLink :to="{ path: '/leads', query: { customer_id: lead.customer.id } }" class="text-muted hover:underline" data-testid="lead-customer-requests">{{ t('vendor.leads.customer.allRequests') }}</NuxtLink></p>
    <UButton v-if="can('vendor.subscriptions.manage')" :to="{ path: newAgreementPath(lead.customer.id), query: { returnTo: `/leads/${lead.id}` } }" color="neutral" variant="outline" size="sm" icon="i-lucide-handshake" data-testid="lead-deal">{{ t('vendor.agreements.newTitle') }}</UButton>
  </div>
  <p v-else-if="!can('vendor.tenants.manage')" class="text-sm text-muted" data-testid="lead-customer-none">{{ t('vendor.leads.customer.none') }}</p>
  <form v-else class="space-y-4" data-testid="lead-customer-form" @submit.prevent="submit">
    <p class="text-sm text-muted">{{ t('vendor.leads.customer.hint') }}</p>
    <UButton v-if="can('vendor.subscriptions.manage') && sharedOnboardingEnabled" :to="{ path: '/customers/new', query: { lead: lead.id, returnTo: `/leads/${lead.id}` } }" color="neutral" variant="outline" size="sm" icon="i-lucide-handshake" data-testid="lead-new-deal">{{ t('vendor.leads.customer.newDeal') }}</UButton>
    <URadioGroup v-model="mode" :items="modeItems" value-key="value" orientation="horizontal" :disabled="!hydrated || busy" data-testid="lead-customer-mode" @update:model-value="mode === 'existing' && searchClients()" />
    <div v-if="mode === 'new'" class="grid gap-4 sm:grid-cols-2">
      <UFormField :label="t('vendor.leads.customer.name')" required class="sm:col-span-2"><UInput v-model="form.name" maxlength="200" class="w-full" :disabled="!hydrated || busy" data-testid="lead-customer-name" /></UFormField>
      <UFormField :label="t('vendor.leads.customer.adminName')"><UInput v-model="form.admin_name" maxlength="120" class="w-full" :disabled="!hydrated || busy" data-testid="lead-customer-admin-name" /></UFormField>
      <UFormField :label="t('vendor.leads.customer.adminLogin')"><UInput v-model="form.admin_login" type="email" dir="ltr" maxlength="100" class="w-full" :disabled="!hydrated || busy" data-testid="lead-customer-admin-login" /></UFormField>
    </div>
    <UFormField v-else :label="t('vendor.leads.customer.existing')" required>
      <USelectMenu v-model="existingId" v-model:search-term="search" :items="existingItems" value-key="value" :ignore-filter="true" :search-input="{ placeholder: t('vendor.leads.customer.search') }" class="w-full" :disabled="!hydrated || busy" data-testid="lead-customer-existing" />
    </UFormField>
    <UAlert v-if="failure" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="t(failure)" data-testid="lead-customer-failure" />
    <UButton type="submit" color="primary" :loading="busy" :disabled="!hydrated || busy || !ready" data-testid="lead-customer-submit">{{ t(`vendor.leads.customer.submit.${mode}`) }}</UButton>
  </form>
</SharedRecordSection>
</template>
