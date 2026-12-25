<script setup lang="ts">
import CrmCustomFieldsCard from '@/components/crm/settings/CrmCustomFieldsCard.vue'
import CrmDistributionCard from '@/components/crm/settings/CrmDistributionCard.vue'
import CrmFollowupCard from '@/components/crm/settings/CrmFollowupCard.vue'
import CrmIntakesSection from '@/components/crm/settings/CrmIntakesSection.vue'
import CrmNamedListCard from '@/components/crm/settings/CrmNamedListCard.vue'
import CrmOutcomeListCard from '@/components/crm/settings/CrmOutcomeListCard.vue'
import CrmPackageListCard from '@/components/crm/settings/CrmPackageListCard.vue'
import CrmPresetCard from '@/components/crm/settings/CrmPresetCard.vue'
import CrmPricingCard from '@/components/crm/settings/CrmPricingCard.vue'
import CrmPrivacyCard from '@/components/crm/settings/CrmPrivacyCard.vue'
import CrmStageListCard from '@/components/crm/settings/CrmStageListCard.vue'
import CrmTermsCard from '@/components/crm/settings/CrmTermsCard.vue'
import { useCrmSettings } from '@/composables/crm/useCrmSettings'

// The CRM application's settings under the Sales & Customers domain: domain-level tabs on top, CRM's preset card and
// pill sub-tabs below, plus calm links to Customers and Products settings. Reading needs `crm.settings.read`, changing
// anything `crm.settings.manage`. Hidden tabs stay mounted (v-show), so an unsaved draft survives a tab switch.
const route = useRoute()
const hydrated = useHydrated()
const { t } = useI18n()
const { can } = useAccess()
const domain = useSettingsDomain('sales-customers')
const { parts, shows, tabItems, activeTab } = useSettingsPage('crm')
const settings = useCrmSettings()
const canManage = computed(() => can('crm.settings.manage'))
// Stages, outcomes, lost reasons and sources bind every branch: only the root company's managers change them.
const canManageLists = computed(() => canManage.value && Boolean(settings.data.value?.can_manage_tenant_lists))
const showsLists = computed(() => shows('stages') || shows('outcomes') || shows('lostReasons') || shows('sources'))
const hasRelatedNav = computed(() => domain.hasPage('customers') || domain.hasPage('products'))
const hasDomainSettingsTab = computed(() => shows('privacy') || hasRelatedNav.value)
const anchoredHash = computed(() => hydrated.value ? route.hash.replace(/^#/, '') : '')
const hasAnchoredCrmPart = computed(() => Boolean(anchoredHash.value) && anchoredHash.value !== 'privacy' && parts.value.some(part => part.id === anchoredHash.value))
const isDomainSettingsTab = computed(() => hasDomainSettingsTab.value && !hasAnchoredCrmPart.value && route.query.tab === 'settings')
const domainTabs = computed(() => domain.buildTabs([
  {
    id: 'customers',
    labelKey: 'settings.domains.sales-customers.tabs.customers',
    to: domain.pageTarget('crm') ?? domain.pageTarget('customers') ?? domain.pageTarget('products') ?? '/settings/apps/crm',
    visible: domain.hasPage('crm') || hasRelatedNav.value,
    active: !isDomainSettingsTab.value,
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
    to: { path: '/settings/apps/crm', query: { tab: 'settings' } },
    visible: hasDomainSettingsTab.value,
    active: isDomainSettingsTab.value,
  },
]))
async function reloadSettings() {
  const result = await settings.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="domain.title.value || t('nav.crm')" :description="domain.description.value || undefined" :icon="domain.icon.value" />
    <SharedRouteTabs v-if="domainTabs.length" :items="domainTabs" :ariaLabel="domain.title.value || t('nav.crm')" data-testid="sales-customers-domain-tabs" />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
      <SharedPageState empty-icon="i-lucide-settings" :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch">
        <template v-if="settings.data.value">
          <div v-show="!isDomainSettingsTab" class="grid gap-(--liwan-gap-card)">
            <CrmPresetCard v-if="shows('preset')" :settings="settings.data.value" :can-edit="canManage" :reload-settings="reloadSettings" />
            <SharedRouteTabs :items="tabItems" variant="pill" :ariaLabel="t('crm.settings.groups.label')" />
          </div>
          <div v-show="!isDomainSettingsTab && activeTab === 'basics'" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-basics">
            <CrmTermsCard v-if="shows('terms')" :settings="settings.data.value" :can-edit="canManage" :reload-settings="reloadSettings" />
            <CrmCustomFieldsCard v-if="shows('customFields')" :settings="settings.data.value" :can-edit="canManage" :reload-settings="reloadSettings" />
          </div>
          <div v-show="!isDomainSettingsTab && activeTab === 'workflow'" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-workflow">
            <div class="grid items-start gap-(--liwan-gap-card) lg:grid-cols-2">
              <CrmFollowupCard v-if="shows('followup')" :settings="settings.data.value" :can-edit="canManage" :reload-settings="reloadSettings" />
              <CrmDistributionCard v-if="shows('distribution')" :settings="settings.data.value" :can-edit="canManage" :reload-settings="reloadSettings" />
            </div>
            <UAlert v-if="showsLists && canManage && !canManageLists" color="info" variant="subtle" icon="i-lucide-lock" :title="t('crm.settings.tenantLists.readOnlyTitle')" :description="t('crm.settings.tenantLists.readOnly')" data-testid="crm-tenant-lists-readonly" />
            <CrmStageListCard v-if="shows('stages')" :can-edit="canManageLists" />
            <div class="grid items-start gap-(--liwan-gap-card) xl:grid-cols-3">
              <CrmOutcomeListCard v-if="shows('outcomes')" :can-edit="canManageLists" />
              <CrmNamedListCard v-if="shows('lostReasons')" kind="lost-reasons" :title="t('crm.settings.lostReasons.title')" :hint="t('crm.settings.lostReasons.hint')" :can-edit="canManageLists" />
              <CrmNamedListCard v-if="shows('sources')" kind="sources" :title="t('crm.settings.sources.title')" :hint="t('crm.settings.sources.hint')" :can-edit="canManageLists" />
            </div>
          </div>
          <div v-show="!isDomainSettingsTab && activeTab === 'intake'" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-intake">
            <CrmIntakesSection v-if="shows('intakes')" :can-edit="canManage" />
          </div>
          <div v-show="!isDomainSettingsTab && activeTab === 'sales'" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-sales">
            <CrmPricingCard v-if="shows('pricing')" :settings="settings.data.value" :can-edit="canManage" :reload-settings="reloadSettings" />
            <CrmPackageListCard v-if="shows('packages')" :can-edit="canManage" />
          </div>
          <div v-show="isDomainSettingsTab || activeTab === 'privacy'" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-privacy">
            <CrmPrivacyCard v-if="shows('privacy')" :settings="settings.data.value" :can-edit="canManage" :reload-settings="reloadSettings" />
          </div>
        </template>
      </SharedPageState>
      <SharedSettingsNavList v-if="hasRelatedNav" test-id="sales-customers-related-nav">
        <SharedSettingsNavRow
          v-if="domain.hasPage('customers')"
          :label="t('customers.title')"
          icon="i-lucide-users-round"
          tint="blue"
          :to="domain.pageTarget('customers')!"
          test-id="sales-customers-nav-customers"
        />
        <SharedSettingsNavRow
          v-if="domain.hasPage('products')"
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
