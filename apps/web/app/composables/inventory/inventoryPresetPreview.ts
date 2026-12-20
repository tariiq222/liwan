import type { InventorySettings, InventorySettingsPatch, InventorySettingsPreset } from '@liwan/contracts'

type PresetKey = keyof InventorySettingsPreset['values']

/** The locale namespace under `inventory.settings` that names each setting a preset can set and its values. */
export const PRESET_KEY_NAMESPACE: Record<PresetKey, string> = { negative_stock: 'negativeStock', valuation: 'valuation', cost_method: 'costMethod' }

/** One setting a preset would change: what it holds now and what the preset sets. */
export interface InventoryPresetChange { key: PresetKey; from: string; to: string }

/**
 * The settings a preset would change; a value the settings already hold is left out. A key the settings do not carry (the
 * valuation keys of a tenant without Finance) is left out too: the server drops it from the preset the same way.
 */
export function inventoryPresetChanges(preset: InventorySettingsPreset, settings: InventorySettings): InventoryPresetChange[] {
  return (Object.keys(preset.values) as PresetKey[]).flatMap((key) => {
    const to = preset.values[key]
    const from = settings[key]
    return to === undefined || from === undefined || from === to ? [] : [{ key, from, to }]
  })
}

/** The settings write that applies the preset: only the values that change, with the revision the page read them at. */
export function inventoryPresetPatch(preset: InventorySettingsPreset, settings: InventorySettings): InventorySettingsPatch {
  const values = Object.fromEntries(inventoryPresetChanges(preset, settings).map(({ key, to }) => [key, to]))
  return { ...values, revision: settings.revision }
}
