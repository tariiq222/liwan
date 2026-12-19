<script setup lang="ts">
import { PurchaseReceiptModeSchema, type PurchaseSettings } from '@liwan/contracts'
import { usePurchaseSettingsCard } from '@/composables/purchase/usePurchaseSettingsCard'

// How goods are received: the mode the tenant chose, and the mode in force, which is read only and can differ when the
// engine the chosen mode needs is missing. Only the manual mode exists today.
const props = defineProps<{ settings: PurchaseSettings; canEdit: boolean; reloadSettings: () => Promise<PurchaseSettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { draft, state, save, revert, reload } = usePurchaseSettingsCard(['receipt_mode'] as const, { settings: () => props.settings, reload: () => props.reloadSettings() })
const locked = computed(() => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading)
const options = computed(() => PurchaseReceiptModeSchema.options.map(value => ({ value, label: t(`purchaseSettings.receipt.options.${value}`), description: t(`purchaseSettings.receipt.options.${value}Hint`) })))
</script>

<template>
  <SharedSettingsCard id="receipt" v-bind="state" :title="t('purchaseSettings.receipt.title')" :description="t('purchaseSettings.receipt.hint')" :can-edit="canEdit" @save="save" @revert="revert" @reload="reload">
    <UFormField :label="t('purchaseSettings.receipt.mode')" :help="t('purchaseSettings.receipt.modeHint')">
      <SharedOptionCards v-model="draft.receipt_mode" :options="options" :disabled="locked" :label="t('purchaseSettings.receipt.mode')" data-testid="purchase-receipt-mode" />
    </UFormField>
    <SharedSettingRow :label="t('purchaseSettings.receipt.effective')" :description="t('purchaseSettings.receipt.effectiveHint')">
      <SharedStatusBadge tone="neutral" :label="t(`purchaseSettings.receipt.options.${settings.receipt_mode_effective}`)" data-testid="purchase-receipt-effective" />
    </SharedSettingRow>
  </SharedSettingsCard>
</template>
