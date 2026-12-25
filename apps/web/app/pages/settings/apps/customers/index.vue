<script setup lang="ts">
import CustomerAutoLinkCard from '@/components/customers/settings/CustomerAutoLinkCard.vue'
import CustomerFieldsCard from '@/components/customers/settings/CustomerFieldsCard.vue'
import CustomerPartyKindsCard from '@/components/customers/settings/CustomerPartyKindsCard.vue'
import CustomerPhoneCountryCard from '@/components/customers/settings/CustomerPhoneCountryCard.vue'
import CustomerSharingCard from '@/components/customers/settings/CustomerSharingCard.vue'
import { useCustomerSettings } from '@/composables/customers/useCustomerSettings'

// The customers service's settings under Settings > Applications: one card per setting. Reading needs `customers.read`
// or `customers.settings.manage`; changing needs the capability in the main company as well, which the server reports as
// `can_manage`. Without it the whole page is read-only and says why. Each card saves only its own fields with the
// revision it was made from, through the page's one save bar.
const { t } = useI18n()
const domain = useSettingsDomain('sales-customers')
const { parts, shows } = useSettingsPage('customers')
const settings = useCustomerSettings()
const isDomainLanding = computed(() => !domain.hasPage('crm'))
const backTo = computed(() => domain.pageTarget('crm') ?? domain.pageTarget('sales') ?? undefined)
const domainTabs = computed(() => isDomainLanding.value
  ? domain.buildTabs([
      {
        id: 'customers',
        labelKey: 'settings.domains.sales-customers.tabs.customers',
        to: '/settings/apps/customers',
        visible: domain.hasPage('customers') || domain.hasPage('products'),
        active: true,
      },
      {
        id: 'sales',
        labelKey: 'settings.domains.sales-customers.tabs.sales',
        to: domain.pageTarget('sales') ?? domain.pageTarget('subscriptions') ?? '/settings/apps/sales',
        visible: domain.hasPage('sales') || domain.hasPage('subscriptions'),
        active: false,
      },
      {
        id: 'settings',
        labelKey: 'settings.domains.sales-customers.tabs.settings',
        to: { path: '/settings/apps/sales', query: { tab: 'settings' } },
        visible: domain.hasPage('sales'),
        active: false,
      },
    ])
  : [])
async function reloadSettings() {
  const result = await settings.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader
      :title="domainTabs.length ? (domain.title.value || t('customers.title')) : t('customers.title')"
      :description="domainTabs.length ? (domain.description.value || undefined) : undefined"
      :icon="domainTabs.length ? domain.icon.value : undefined"
      :back-to="domainTabs.length ? undefined : backTo"
      :back-label="domainTabs.length ? undefined : (domain.title.value || undefined)"
    />
    <SharedRouteTabs v-if="domainTabs.length" :items="domainTabs" :ariaLabel="domain.title.value || t('customers.title')" data-testid="sales-customers-domain-tabs" />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
      <SharedPageState empty-icon="i-lucide-settings" :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch">
        <template v-if="settings.data.value">
          <UAlert v-if="!settings.data.value.can_manage" color="info" variant="subtle" icon="i-lucide-lock" :title="t('customers.settings.readOnlyTitle')" :description="t('customers.settings.readOnly')" data-testid="customers-settings-readonly" />
          <CustomerSharingCard v-if="shows('sharing')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          <CustomerPartyKindsCard v-if="shows('partyKinds')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          <CustomerPhoneCountryCard v-if="shows('phoneCountry')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          <CustomerAutoLinkCard v-if="shows('autoLink')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          <CustomerFieldsCard v-if="shows('fields')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
        </template>
      </SharedPageState>
      <SharedSettingsNavList v-if="isDomainLanding && domain.hasPage('products')" test-id="customers-related-nav">
        <SharedSettingsNavRow
          :label="t('products.title')"
          :summary="t('products.settings.sharing.hint')"
          icon="i-lucide-box"
          tint="amber"
          :to="domain.pageTarget('products')!"
          test-id="sales-customers-nav-products"
        />
      </SharedSettingsNavList>
    </template>
  </SharedSettingsPage>
</template>
