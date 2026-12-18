import type { InventorySettings, InventorySettingsPatch, InventorySettingsPreset } from '@liwan/contracts'

type PresetKey = keyof InventorySettingsPreset['values']

/** One setting a preset would change: what it holds now and what the preset sets. */
export interface InventoryPresetChange { key: PresetKey; from: InventorySettings[PresetKey]; to: InventorySettings[PresetKey] }

/** The settings a preset would change; a value the settings already hold is left out. */
export function inventoryPresetChanges(preset: InventorySettingsPreset, settings: InventorySettings): InventoryPresetChange[] {
  return (Object.keys(preset.values) as PresetKey[]).flatMap(key =>
    settings[key] === preset.values[key] ? [] : [{ key, from: settings[key], to: preset.values[key] }])
}

/** The settings write that applies the preset: only the values that change, with the revision the page read them at. */
export function inventoryPresetPatch(preset: InventorySettingsPreset, settings: InventorySettings): InventorySettingsPatch {
  const values = Object.fromEntries(inventoryPresetChanges(preset, settings).map(({ key, to }) => [key, to]))
  return { ...values, revision: settings.revision }
}
