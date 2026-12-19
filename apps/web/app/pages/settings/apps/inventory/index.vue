<script setup lang="ts">
import { useInventoryPresets, useInventorySettings } from '@/composables/inventory/useInventorySettings'
import { useInventoryValuationState } from '@/composables/inventory/useInventoryValuation'

// The inventory settings under Settings > Applications: the negative-stock policy and the sector presets. Any internal user
// reads; changing needs `inventory.settings.manage` in the main company, which the server reports as `can_manage`. Without
// it the page is read-only and says why. Each card saves only its own fields with the revision it was made from. The valuation
// card exists only while the tenant has Finance (the settings then carry `valuation`); editing it also needs `can_manage_valuation`.
const { t } = useI18n()
const { can } = useAccess()
const { parts, shows } = useSettingsPage('inventory')
const settings = useInventorySettings()
const valuationShown = computed(() => shows('valuation') && settings.data.value?.valuation !== undefined)
// The state only adds the delivery warning, so a manager without the closing right still gets the card.
const valuationState = useInventoryValuationState(() => valuationShown.value && can('finance.closing.read'))
// The presets are read by the settings manager only: the card is absent for a reader.
const presets = useInventoryPresets(() => shows('presets'))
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
    <SharedPageHeader :title="t('inventory.title')" />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
      <SharedPageState empty-icon="i-lucide-settings" :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch">
        <template v-if="settings.data.value">
          <UAlert v-if="!settings.data.value.can_manage" color="info" variant="subtle" icon="i-lucide-lock" :title="t('inventory.settings.readOnlyTitle')" :description="t('inventory.settings.readOnly')" data-testid="inventory-settings-readonly" />
          <InventoryPresetsCard v-if="shows('presets') && presets.data.value" :settings="settings.data.value" :presets="presets.data.value.items" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" :reload-presets="reloadPresets" />
          <InventoryNegativeStockCard v-if="shows('negative-stock')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          <InventoryValuationCard v-if="valuationShown" :settings="settings.data.value" :state="valuationState.data.value" :can-edit="settings.data.value.can_manage && settings.data.value.can_manage_valuation === true" :reload-settings="reloadSettings" />
        </template>
      </SharedPageState>
    </template>
  </SharedSettingsPage>
</template>
