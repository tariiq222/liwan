<script setup lang="ts">
import ProductSharingCard from '@/components/products/settings/ProductSharingCard.vue'
import { useProductSettings } from '@/composables/products/useProductSettings'

// The products service's settings under Settings > Applications: one card per setting. Reading needs `products.read`
// or `products.settings.manage`; changing needs the capability in the main company as well, which the server reports as
// `can_manage`. Without it the whole page is read-only and says why. Each card saves only its own fields with the
// revision it was made from, through the page's one save bar.
const { t } = useI18n()
const domain = useSettingsDomain('sales-customers')
const { parts, shows } = useSettingsPage('products')
const settings = useProductSettings()
const isDomainLanding = computed(() => !domain.hasPage('crm') && !domain.hasPage('customers'))
const backTo = computed(() => domain.pageTarget('crm') ?? domain.pageTarget('customers') ?? domain.pageTarget('sales') ?? undefined)
const domainTabs = computed(() => isDomainLanding.value
  ? domain.buildTabs([
      {
        id: 'customers',
        labelKey: 'settings.domains.sales-customers.tabs.customers',
        to: '/settings/apps/products',
        visible: domain.hasPage('products'),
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
      :title="domainTabs.length ? (domain.title.value || t('products.title')) : t('products.title')"
      :description="domainTabs.length ? (domain.description.value || undefined) : undefined"
      :icon="domainTabs.length ? domain.icon.value : undefined"
      :back-to="domainTabs.length ? undefined : backTo"
      :back-label="domainTabs.length ? undefined : (domain.title.value || undefined)"
    />
    <SharedRouteTabs v-if="domainTabs.length" :items="domainTabs" :ariaLabel="domain.title.value || t('products.title')" data-testid="sales-customers-domain-tabs" />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
      <SharedPageState empty-icon="i-lucide-settings" :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch">
        <template v-if="settings.data.value">
          <UAlert v-if="!settings.data.value.can_manage" color="info" variant="subtle" icon="i-lucide-lock" :title="t('products.settings.readOnlyTitle')" :description="t('products.settings.readOnly')" data-testid="products-settings-readonly" />
          <ProductSharingCard v-if="shows('sharing')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
        </template>
      </SharedPageState>
    </template>
  </SharedSettingsPage>
</template>
