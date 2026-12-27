<script setup lang="ts">
import SalesDeliveryCard from '@/components/sales/settings/SalesDeliveryCard.vue'
import SalesInvoicingCard from '@/components/sales/settings/SalesInvoicingCard.vue'
import SalesOpportunityCard from '@/components/sales/settings/SalesOpportunityCard.vue'
import SalesPaymentCard from '@/components/sales/settings/SalesPaymentCard.vue'
import SalesPresetsCard from '@/components/sales/settings/SalesPresetsCard.vue'
import SalesQuotationsCard from '@/components/sales/settings/SalesQuotationsCard.vue'
import SalesVisibilityCard from '@/components/sales/settings/SalesVisibilityCard.vue'
import { useSalesPresets } from '@/composables/sales/useSalesPresets'
import { useSalesSettings } from '@/composables/sales/useSalesSettings'

// The sales settings under the Sales & Customers domain: domain tabs on top, calm navigation to Subscriptions and
// Quotation templates, and one card per setting group. Changing needs `sales.settings.manage` in the main company.
// When CRM is absent, the domain's Settings tab stays local to this page (v-show preserves unsaved drafts).
const SETTINGS_PART_IDS = new Set(['presets', 'visibility'])
const MAIN_PART_IDS = new Set(['quotations', 'invoicing', 'opportunity', 'delivery', 'payments'])

const route = useRoute()
const hydrated = useHydrated()
const { t } = useI18n()
const domain = useSettingsDomain('sales-customers')
const { parts, shows } = useSettingsPage('sales')
const settings = useSalesSettings()
// The presets are read by the settings manager only: the card is absent for a reader.
const presets = useSalesPresets(() => shows('presets'))
const splitLocalSettings = computed(() => !domain.hasPage('crm') && (shows('presets') || shows('visibility')))
const anchoredHash = computed(() => hydrated.value ? route.hash.replace(/^#/, '') : '')
const isLocalSettingsTab = computed(() => {
  if (!splitLocalSettings.value) return false
  if (MAIN_PART_IDS.has(anchoredHash.value)) return false
  if (SETTINGS_PART_IDS.has(anchoredHash.value)) return true
  return route.query.tab === 'settings'
})
const hasRelatedNav = computed(() => domain.hasPage('subscriptions') || shows('templates'))
const domainTabs = computed(() => domain.buildTabs([
  {
    id: 'customers',
    labelKey: 'settings.domains.sales-customers.tabs.customers',
    to: domain.pageTarget('crm') ?? domain.pageTarget('customers') ?? domain.pageTarget('products') ?? '/settings/apps/crm',
    visible: domain.hasPage('crm') || domain.hasPage('customers') || domain.hasPage('products'),
    active: false,
  },
  {
    id: 'sales',
    labelKey: 'settings.domains.sales-customers.tabs.sales',
    to: '/settings/apps/sales',
    visible: domain.hasPage('sales') || domain.hasPage('subscriptions'),
    active: !isLocalSettingsTab.value,
  },
  {
    id: 'settings',
    labelKey: 'settings.domains.sales-customers.tabs.settings',
    to: domain.hasPage('crm') ? { path: '/settings/apps/crm', query: { tab: 'settings' } } : { path: '/settings/apps/sales', query: { tab: 'settings' } },
    visible: domain.hasPage('crm') || splitLocalSettings.value,
    active: isLocalSettingsTab.value,
  },
]))
async function reloadPresets() {
  const result = await presets.refetch()
  if (result.isError) throw result.error
}
async function reloadSettings() {
  const result = await settings.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="domain.title.value || t('sales.title')" :description="domain.description.value || undefined" :icon="domain.icon.value" />
    <SharedRouteTabs v-if="domainTabs.length" :items="domainTabs" :ariaLabel="domain.title.value || t('sales.title')" data-testid="sales-customers-domain-tabs" />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
      <SharedPageState empty-icon="i-lucide-settings" :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch">
        <template v-if="settings.data.value">
          <UAlert v-if="!settings.data.value.can_manage" color="info" variant="subtle" icon="i-lucide-lock" :title="t('sales.settings.readOnlyTitle')" :description="t('sales.settings.readOnly')" data-testid="sales-settings-readonly" />
          <div v-show="!splitLocalSettings || isLocalSettingsTab" class="grid gap-(--liwan-gap-card)" data-testid="sales-panel-settings">
            <SalesPresetsCard v-if="shows('presets') && presets.data.value" :settings="settings.data.value" :presets="presets.data.value.items" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" :reload-presets="reloadPresets" />
            <SalesVisibilityCard v-if="shows('visibility')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          </div>
          <div v-show="!isLocalSettingsTab" class="grid gap-(--liwan-gap-card)" data-testid="sales-panel-main">
            <SalesQuotationsCard v-if="shows('quotations')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
            <SalesInvoicingCard v-if="shows('invoicing') && settings.data.value.invoice_down_payment !== undefined" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
            <SalesOpportunityCard v-if="shows('opportunity') && settings.data.value.opportunity_win !== undefined" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
            <SalesDeliveryCard v-if="shows('delivery') && settings.data.value.delivery_mode !== undefined" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
            <SalesPaymentCard v-if="shows('payments') && settings.data.value.payment_to_confirm !== undefined" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          </div>
        </template>
      </SharedPageState>
      <SharedSettingsNavList v-if="hasRelatedNav" v-show="!isLocalSettingsTab" test-id="sales-related-nav">
        <SharedSettingsNavRow
          v-if="domain.hasPage('subscriptions')"
          :label="t('subscriptions.title')"
          icon="i-lucide-repeat"
          tint="sky"
          :to="domain.pageTarget('subscriptions')!"
          test-id="sales-domain-nav-subscriptions"
        />
        <SharedSettingsNavRow
          v-if="shows('templates')"
          :label="t('sales.templates.title')"
          icon="i-lucide-files"
          tint="blue"
          to="/settings/apps/sales/templates"
          test-id="sales-domain-nav-templates"
        />
      </SharedSettingsNavList>
    </template>
  </SharedSettingsPage>
</template>
