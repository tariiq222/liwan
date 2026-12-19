<script setup lang="ts">
import PurchaseApprovalCard from '@/components/purchase/settings/PurchaseApprovalCard.vue'
import PurchasePresetsCard from '@/components/purchase/settings/PurchasePresetsCard.vue'
import PurchaseReceiptCard from '@/components/purchase/settings/PurchaseReceiptCard.vue'
import { usePurchasePresets, usePurchaseSettings } from '@/composables/purchase/usePurchaseSettings'

// The purchase settings under Settings > Applications: one card per group. Changing needs `purchase.settings.manage` in
// the main company, which the server reports as `can_manage`; without it the page is read-only and says why. Each card
// saves only its own fields with the revision it was made from, through the page's one save bar. The presets card is
// the manager's and stays absent while the server offers no preset (it has no sidebar entry for that reason).
const { t } = useI18n()
const { parts, shows } = useSettingsPage('purchase')
const settings = usePurchaseSettings()
const presets = usePurchasePresets(() => settings.data.value?.can_manage === true)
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
    <SharedPageHeader :title="t('purchase.title')" />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
      <SharedPageState empty-icon="i-lucide-settings" :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch">
        <template v-if="settings.data.value">
          <UAlert v-if="!settings.data.value.can_manage" color="info" variant="subtle" icon="i-lucide-lock" :title="t('purchaseSettings.readOnlyTitle')" :description="t('purchaseSettings.readOnly')" data-testid="purchase-settings-readonly" />
          <PurchasePresetsCard v-if="presets.data.value?.items.length" :settings="settings.data.value" :presets="presets.data.value.items" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" :reload-presets="reloadPresets" />
          <PurchaseApprovalCard v-if="shows('approval')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          <PurchaseReceiptCard v-if="shows('receipt')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
        </template>
      </SharedPageState>
    </template>
  </SharedSettingsPage>
</template>
