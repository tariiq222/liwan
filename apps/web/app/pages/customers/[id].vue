<script setup lang="ts">
import type { PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import type { RowAction } from '@liwan/ui/app/components/shared/data/RowActions.vue'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import CustomerOwnerHistory from '@/components/customers/CustomerOwnerHistory.vue'
import StatementLinkCard from '@/components/payments/StatementLinkCard.vue'
import { owningListBack, recordChildTo } from '@/utils/recordListOrigin'
import { normalizedPath } from '@/utils/routePath'
import { ApiError } from '@/composables/useApi'
import { customerName } from '@/composables/customers/customerName'
import { useArchiveCustomer, useCustomer, useRestoreCustomer } from '@/composables/customers/useCustomers'

const route = useRoute()
const sourcePaths = useRecordListPaths(['/customers'])
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const id = computed(() => Number(route.params.id))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
// A trailing slash still names the record, not a child page.
const isDetail = computed(() => normalizedPath(route.path) === `/customers/${route.params.id}`)
const query = useCustomer(computed(() => isDetail.value && validId.value ? id.value : null))
const customer = computed(() => query.data.value)
const displayName = computed(() => customer.value ? customerName(customer.value, t) : '')
// Invalid ids have no record to load and use the same not-found state as an unknown positive id.
const pageError = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))
const canManage = computed(() => can('customers.manage'))
// Erasing and exporting personal data are system-administrator rights of their own, not part of managing customers.
const canPrivacy = computed(() => can('customers.erase') || can('customers.privacy.export'))
// A long address may wrap at the @ instead of inside a word.
const emailParts = computed(() => {
  const email = customer.value?.email ?? ''
  const at = email.indexOf('@')
  return at < 0 ? { local: email, domain: '' } : { local: email.slice(0, at), domain: email.slice(at) }
})

// A contact (a customer with a parent) has no identity of its own; a commercial party shows it.
const addressLines = computed(() => {
  const address = customer.value?.address
  if (!address) return []
  return [address.street, address.street2, [address.city, address.zip].filter(Boolean).join(' '), address.country?.name].filter((line): line is string => !!line)
})

const confirmArchive = ref(false)
const { mutateAsync: archive, isPending: archiving } = useArchiveCustomer()
const { mutateAsync: restore, isPending: restoring } = useRestoreCustomer()
const archivePending = computed(() => archiving.value || restoring.value)
const archiveError = ref<unknown>(null)
async function toggleArchive() {
  if (!customer.value || !hydrated.value || archivePending.value) return
  try {
    if (customer.value.active) await archive(customer.value.id)
    else await restore(customer.value.id)
    confirmArchive.value = false
    archiveError.value = null
  } catch (failure) { archiveError.value = failure }
}

const headerTags = computed<PageHeaderTag[]>(() => customer.value
  ? [
      { label: t(customer.value.is_company ? 'customers.kind.company' : 'customers.kind.person'), kind: 'category', icon: customer.value.is_company ? 'i-lucide-building-2' : 'i-lucide-user-round' },
      { label: t(customer.value.active ? 'customers.status.active' : 'customers.status.archived'), tone: customer.value.active ? 'success' : 'neutral' },
    ]
  : [])
const menuActions = computed<RowAction[]>(() => {
  if (!customer.value) return []
  const actions: RowAction[] = []
  if (canManage.value) {
    actions.push({
      label: customer.value.active ? t('customers.archive') : t('customers.restore'),
      icon: customer.value.active ? 'i-lucide-archive' : 'i-lucide-archive-restore',
      destructive: customer.value.active,
      onSelect: () => { confirmArchive.value = !confirmArchive.value },
    })
  }
  if (canPrivacy.value) {
    actions.push({ label: t('customers.privacy.open'), icon: 'i-lucide-shield-check', to: recordChildTo(`/customers/${id.value}/privacy`, route.query, sourcePaths.value, route.hash) })
  }
  return actions
})
</script>

<template>
  <SharedRecordPage
    v-if="isDetail"
    :keep-content="!!customer"
    :title="displayName || t('customers.recordTitle')"
    :tags="headerTags"
    :back-to="backTo"
    :loading="query.isLoading.value"
    :error="pageError"
    @retry="query.refetch"
  >
    <template v-if="customer && (canManage || canPrivacy)" #actions>
      <UButton v-if="canManage" color="primary" icon="i-lucide-pencil" :disabled="!hydrated" :to="recordChildTo(`/customers/${id}/edit`, route.query, sourcePaths, route.hash)" :label="t('app.edit')" data-testid="customer-edit" @click="!hydrated && $event.preventDefault()" />
      <SharedRowActions :actions="menuActions" :label="t('customers.rowActions', { name: displayName })" :disabled="archivePending" />
    </template>
    <SharedInlineConfirm
      v-if="customer && confirmArchive"
      :color="customer.active ? 'error' : 'primary'"
      :title="t(customer.active ? 'customers.archiveConfirm' : 'customers.restoreConfirm', { name: displayName })"
      :description="archiveError ? t('errors.generic') : t(customer.active ? 'customers.archiveHint' : 'customers.restoreHint')"
      :confirm-label="customer.active ? t('customers.archive') : t('customers.restore')"
      :pending="archivePending"
      @confirm="toggleArchive"
      @cancel="confirmArchive = false; archiveError = null"
    />
    <SharedIdentityCard v-if="customer" :id="customer.id" :name="displayName" :subtitle="t(customer.is_company ? 'customers.kind.company' : 'customers.kind.person')" />
    <!-- A contact pays through its company: only a commercial party has a statement. -->
    <StatementLinkCard v-if="customer && !customer.parent" :key="customer.id" :customer-id="customer.id" />
    <CustomerOwnerHistory v-if="customer" :key="customer.id" :customer-id="customer.id" />
    <template v-if="customer" #aside>
      <SharedPropertiesPanel :title="t('customers.record.details')">
        <SharedPropertyRow v-if="customer.phone" :label="t('customers.form.phone')"><a :href="`tel:${customer.phone}`" class="hover:underline"><bdi dir="ltr" class="tabular-nums" data-testid="customer-phone-value">{{ customer.phone }}</bdi></a></SharedPropertyRow>
        <SharedPropertyRow v-else :label="t('customers.form.phone')" />
        <SharedPropertyRow v-if="customer.email" :label="t('customers.form.email')"><bdi dir="ltr" data-testid="customer-email-value">{{ emailParts.local }}<wbr>{{ emailParts.domain }}</bdi></SharedPropertyRow>
        <SharedPropertyRow v-else :label="t('customers.form.email')" />
        <SharedPropertyRow :label="t('customers.owner')" :value="customer.owner?.name ?? t('customers.noOwner')" data-testid="customer-owner-value" />
        <SharedPropertyRow :label="t('customers.record.since')"><bdi dir="ltr" class="tabular-nums" data-testid="customer-since-value">{{ formatDate(customer.created_at) }}</bdi></SharedPropertyRow>
        <SharedPropertyRow :label="t('customers.record.parent')" :value="customer.parent?.name" />
        <SharedPropertyRow :label="t('customers.record.scope')" :value="customer.company?.name ?? t('customers.sharedByAllBranches')" />
        <template v-if="!customer.parent">
          <SharedPropertyRow :label="t('customers.form.legalName')" :value="customer.legal_name" data-testid="customer-legal-name-value" />
          <SharedPropertyRow :label="t('customers.form.externalRef')"><bdi v-if="customer.external_ref" dir="ltr" data-testid="customer-external-ref-value">{{ customer.external_ref }}</bdi></SharedPropertyRow>
          <SharedPropertyRow :label="t('customers.form.taxNumber')"><bdi v-if="customer.tax_number" dir="ltr" class="tabular-nums" data-testid="customer-tax-number-value">{{ customer.tax_number }}</bdi></SharedPropertyRow>
          <SharedPropertyRow :label="t('customers.form.commercialRegistration')"><bdi v-if="customer.commercial_registration" dir="ltr" class="tabular-nums" data-testid="customer-commercial-registration-value">{{ customer.commercial_registration }}</bdi></SharedPropertyRow>
          <SharedPropertyRow :label="t('customers.record.address')">
            <ul v-if="addressLines.length" class="flex flex-col gap-0.5" data-testid="customer-address-value">
              <li v-for="line in addressLines" :key="line">{{ line }}</li>
            </ul>
          </SharedPropertyRow>
          <SharedPropertyRow :label="t('customers.record.logo')" :value="t(customer.has_logo ? 'customers.record.hasLogo' : 'customers.record.noLogo')" data-testid="customer-has-logo" />
        </template>
        <SharedCustomFieldRows v-if="customer.properties.length" :fields="customer.properties" :editable="false" />
      </SharedPropertiesPanel>
    </template>
  </SharedRecordPage>
  <NuxtPage v-else />
</template>
