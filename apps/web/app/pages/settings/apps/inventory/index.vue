<script setup lang="ts">
import { useInventoryPresets, useInventorySettings } from '@/composables/inventory/useInventorySettings'
import { useInventoryValuationState } from '@/composables/inventory/useInventoryValuation'

// The inventory settings under the Inventory & Purchase domain: negative-stock policy on the Inventory tab, and sector
// presets plus valuation on the Settings tab (mounted with v-show so unsaved drafts survive tab switches). Any internal
// user reads; changing needs `inventory.settings.manage` in the main company. The valuation card exists only with Finance.
const SETTINGS_PART_IDS = new Set(['presets', 'valuation'])

const route = useRoute()
const hydrated = useHydrated()
const { t } = useI18n()
const { can } = useAccess()
const domain = useSettingsDomain('inventory-purchase')
const { parts, shows } = useSettingsPage('inventory')
const settings = useInventorySettings(() => parts.value.length > 0)
const valuationShown = computed(() => shows('valuation') && settings.data.value?.valuation !== undefined)
// The state only adds the delivery warning, so a manager without the closing right still gets the card.
const valuationState = useInventoryValuationState(() => valuationShown.value && can('finance.closing.read'))
// The presets are read by the settings manager only: the card is absent for a reader.
const presets = useInventoryPresets(() => shows('presets'))
const hasSettingsTab = computed(() => shows('presets') || shows('valuation'))
const anchoredHash = computed(() => hydrated.value ? route.hash.replace(/^#/, '') : '')
const isSettingsTab = computed(() => {
  if (!hasSettingsTab.value) return false
  if (anchoredHash.value === 'negative-stock') return false
  if (SETTINGS_PART_IDS.has(anchoredHash.value)) return true
  return route.query.tab === 'settings'
})
const domainTabs = computed(() => domain.buildTabs([
  {
    id: 'inventory',
    labelKey: 'settings.domains.inventory-purchase.tabs.inventory',
    to: '/settings/apps/inventory',
    visible: domain.hasPage('inventory'),
    active: !isSettingsTab.value,
  },
  {
    id: 'purchase',
    labelKey: 'settings.domains.inventory-purchase.tabs.purchase',
    to: domain.pageTarget('purchase') ?? '/settings/apps/purchase',
    visible: domain.hasPage('purchase'),
    active: false,
  },
  {
    id: 'settings',
    labelKey: 'settings.domains.inventory-purchase.tabs.settings',
    to: { path: '/settings/apps/inventory', query: { tab: 'settings' } },
    visible: hasSettingsTab.value,
    active: isSettingsTab.value,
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
    <SharedPageHeader :title="domain.title.value || t('inventory.title')" :description="domain.description.value || undefined" :icon="domain.icon.value" />
    <SharedRouteTabs v-if="domainTabs.length" :items="domainTabs" :ariaLabel="domain.title.value || t('inventory.title')" data-testid="inventory-purchase-domain-tabs" />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
      <SharedPageState empty-icon="i-lucide-settings" :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch">
        <template v-if="settings.data.value">
          <UAlert v-if="!settings.data.value.can_manage" color="info" variant="subtle" icon="i-lucide-lock" :title="t('inventory.settings.readOnlyTitle')" :description="t('inventory.settings.readOnly')" data-testid="inventory-settings-readonly" />
          <div v-show="!isSettingsTab" class="grid gap-(--liwan-gap-card)" data-testid="inventory-panel-main">
            <InventoryNegativeStockCard v-if="shows('negative-stock')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          </div>
          <div v-if="hasSettingsTab" v-show="isSettingsTab" class="grid gap-(--liwan-gap-card)" data-testid="inventory-panel-settings">
            <InventoryPresetsCard v-if="shows('presets') && presets.data.value" :settings="settings.data.value" :presets="presets.data.value.items" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" :reload-presets="reloadPresets" />
            <InventoryValuationCard v-if="valuationShown" :settings="settings.data.value" :state="valuationState.data.value" :can-edit="settings.data.value.can_manage && settings.data.value.can_manage_valuation === true" :reload-settings="reloadSettings" />
          </div>
        </template>
      </SharedPageState>
    </template>
  </SharedSettingsPage>
</template>
