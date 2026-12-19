import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  InventorySettingsPresetListSchema, InventorySettingsSchema, type InventorySettings, type InventorySettingsPatch, type InventorySettingsPreset,
} from '@liwan/contracts'
import { inventoryKeys } from './inventoryKeys'
import { inventoryPresetPatch } from './inventoryPresetPreview'

/** The settings are read by every internal user of the application. */
export function useInventorySettings(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => inventoryKeys.settings(me.value?.company?.id)),
    enabled: computed(() => toValue(enabled) && !!me.value),
    queryFn: () => $api('/api/v1/inventory/settings', { schema: InventorySettingsSchema }),
  })
}

/** One PATCH with the revision the draft was made from; a stale revision answers 409 and the card reloads. */
export function useSaveInventorySettings() {
  const { $api } = useApi()
  const qc = useQueryClient()
  const { me } = useMe()
  return useMutation({
    mutationFn: async (body: InventorySettingsPatch) => {
      const saved = await $api('/api/v1/inventory/settings', { method: 'PATCH', body, schema: InventorySettingsSchema })
      qc.setQueryData(inventoryKeys.settings(me.value?.company?.id), saved)
      await qc.invalidateQueries({ queryKey: inventoryKeys.presets(me.value?.company?.id) })
      // A valuation switch changes what the valuation state and the closing preview report.
      await qc.invalidateQueries({ queryKey: inventoryKeys.valuationAll })
      return saved
    },
  })
}

/** The sector presets: structured values the settings page previews against the current settings and applies with its ordinary write. */
export function useInventoryPresets(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => inventoryKeys.presets(me.value?.company?.id)),
    enabled: computed(() => toValue(enabled) && !!me.value),
    queryFn: () => $api('/api/v1/inventory/settings/presets', { schema: InventorySettingsPresetListSchema }),
  })
}

export function useApplyInventoryPreset() {
  const save = useSaveInventorySettings()
  return useMutation({
    mutationFn: (args: { preset: InventorySettingsPreset; settings: InventorySettings }) => save.mutateAsync(inventoryPresetPatch(args.preset, args.settings)),
  })
}
