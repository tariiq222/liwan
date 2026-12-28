import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { PurchaseSettingsPresetListSchema, PurchaseSettingsSchema, type PurchaseSettingsPatch } from '@liwan/contracts'

// The settings and the presets are per company, like the orders they govern.
const settingsKey = (companyId: number | undefined) => ['purchase', 'settings', { companyId }] as const
const presetsKey = (companyId: number | undefined) => ['purchase', 'settings-presets', { companyId }] as const

/** The settings are read by every holder of the application's read right; changing them needs `purchase.settings.manage`. */
export function usePurchaseSettings(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => settingsKey(me.value?.company?.id)),
    enabled: computed(() => toValue(enabled) && !!me.value),
    queryFn: () => $api('/api/v1/purchase/settings', { schema: PurchaseSettingsSchema }),
  })
}

/** One PATCH with the revision the draft was made from; a stale revision answers 409 and the card reloads. */
export function useSavePurchaseSettings() {
  const { $api } = useApi()
  const qc = useQueryClient()
  const { me } = useMe()
  return useMutation({
    mutationFn: async (body: PurchaseSettingsPatch) => {
      const saved = await $api('/api/v1/purchase/settings', { method: 'PATCH', body, schema: PurchaseSettingsSchema })
      qc.setQueryData(settingsKey(me.value?.company?.id), saved)
      await qc.invalidateQueries({ queryKey: presetsKey(me.value?.company?.id) })
      return saved
    },
  })
}

/** The sector presets: structured values the page previews against the current settings and applies with its ordinary write. Read by the settings manager. */
export function usePurchasePresets(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => presetsKey(me.value?.company?.id)),
    enabled: computed(() => toValue(enabled) && !!me.value),
    queryFn: () => $api('/api/v1/purchase/settings/presets', { schema: PurchaseSettingsPresetListSchema }),
  })
}

/**
 * Creates the two-stage default approval process of the company and stores the settings the server reports.
 */
export function useCreateDefaultPurchaseProcess() {
  const { $api } = useApi()
  const qc = useQueryClient()
  const { me } = useMe()
  return useMutation({
    mutationFn: async () => {
      const key = settingsKey(me.value?.company?.id)
      const saved = await $api('/api/v1/purchase/settings/approval/default-process', { method: 'POST', schema: PurchaseSettingsSchema })
      qc.setQueryData(key, saved)
      await qc.invalidateQueries({ queryKey: key })
      return saved
    },
  })
}
