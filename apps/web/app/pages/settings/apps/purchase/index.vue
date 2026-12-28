<script setup lang="ts">
import PurchaseApprovalCard from '@/components/purchase/settings/PurchaseApprovalCard.vue'
import PurchasePresetsCard from '@/components/purchase/settings/PurchasePresetsCard.vue'
import PurchaseReceiptCard from '@/components/purchase/settings/PurchaseReceiptCard.vue'
import { usePurchasePresets, usePurchaseSettings } from '@/composables/purchase/usePurchaseSettings'

// The purchase settings under the Inventory & Purchase domain: approval and receipt cards on the Purchase tab, and sector
// presets on the Settings tab when the server offers presets (mounted with v-show so unsaved drafts survive tab switches).
// Changing needs `purchase.settings.manage` in the main company, which the server reports as `can_manage`.
const MAIN_PART_IDS = new Set(['approval', 'receipt'])

const route = useRoute()
const hydrated = useHydrated()
const { t } = useI18n()
const domain = useSettingsDomain('inventory-purchase')
const { parts, shows } = useSettingsPage('purchase')
const settings = usePurchaseSettings(() => parts.value.length > 0)
const presets = usePurchasePresets(() => parts.value.length > 0 && settings.data.value?.can_manage === true)
const hasPresets = computed(() => Boolean(presets.data.value?.items.length))
const anchoredHash = computed(() => hydrated.value ? route.hash.replace(/^#/, '') : '')
const isSettingsTab = computed(() => {
  if (!hasPresets.value) return false
  if (MAIN_PART_IDS.has(anchoredHash.value)) return false
  if (anchoredHash.value === 'presets') return true
  return route.query.tab === 'settings'
})
const domainTabs = computed(() => domain.buildTabs([
  {
    id: 'inventory',
    labelKey: 'settings.domains.inventory-purchase.tabs.inventory',
    to: domain.pageTarget('inventory') ?? '/settings/apps/inventory',
    visible: domain.hasPage('inventory'),
    active: false,
  },
  {
    id: 'purchase',
    labelKey: 'settings.domains.inventory-purchase.tabs.purchase',
    to: '/settings/apps/purchase',
    visible: domain.hasPage('purchase'),
    active: !isSettingsTab.value,
  },
  {
    id: 'settings',
    labelKey: 'settings.domains.inventory-purchase.tabs.settings',
    to: { path: '/settings/apps/purchase', query: { tab: 'settings' } },
    visible: hasPresets.value,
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
    <SharedPageHeader :title="domain.title.value || t('purchase.title')" :description="domain.description.value || undefined" :icon="domain.icon.value" />
    <SharedRouteTabs v-if="domainTabs.length" :items="domainTabs" :ariaLabel="domain.title.value || t('purchase.title')" data-testid="inventory-purchase-domain-tabs" />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
      <SharedPageState empty-icon="i-lucide-settings" :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch">
        <template v-if="settings.data.value">
          <UAlert v-if="!settings.data.value.can_manage" color="info" variant="subtle" icon="i-lucide-lock" :title="t('purchaseSettings.readOnlyTitle')" :description="t('purchaseSettings.readOnly')" data-testid="purchase-settings-readonly" />
          <div v-show="!isSettingsTab" class="grid gap-(--liwan-gap-card)" data-testid="purchase-panel-main">
            <PurchaseApprovalCard v-if="shows('approval')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
            <PurchaseReceiptCard v-if="shows('receipt')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          </div>
          <div v-if="hasPresets" v-show="isSettingsTab" class="grid gap-(--liwan-gap-card)" data-testid="purchase-panel-settings">
            <PurchasePresetsCard :settings="settings.data.value" :presets="presets.data.value!.items" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" :reload-presets="reloadPresets" />
          </div>
        </template>
      </SharedPageState>
    </template>
  </SharedSettingsPage>
</template>
