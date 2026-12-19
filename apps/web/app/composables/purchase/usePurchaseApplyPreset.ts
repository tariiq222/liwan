import { useMutation } from '@tanstack/vue-query'
import type { PurchaseSettings, PurchaseSettingsPreset } from '@liwan/contracts'
import { purchasePresetPatch } from './purchasePresetPreview'
import { useSavePurchaseSettings } from './usePurchaseSettings'

/**
 * Applies a preset with the ordinary settings write (`PATCH /purchase/settings`, the same capability and validation);
 * saving refreshes the presets, whose `matches` follow the settings.
 */
export function useApplyPurchasePreset() {
  const save = useSavePurchaseSettings()
  return useMutation({
    mutationFn: (args: { preset: PurchaseSettingsPreset; settings: PurchaseSettings }) => save.mutateAsync(purchasePresetPatch(args.preset, args.settings)),
  })
}
