import type { PurchaseSettings, PurchaseSettingsPatch, PurchaseSettingsPreset } from '@liwan/contracts'

type PresetKey = keyof PurchaseSettingsPreset['values']

/** One setting a preset would change: what it holds now and what the preset sets. */
export interface PurchasePresetChange { key: PresetKey; from: PurchaseSettings[PresetKey]; to: NonNullable<PurchaseSettingsPreset['values'][PresetKey]> }

/** The settings a preset would change; a value the settings already hold is left out. */
export function purchasePresetChanges(preset: PurchaseSettingsPreset, settings: PurchaseSettings): PurchasePresetChange[] {
  return (Object.keys(preset.values) as PresetKey[]).flatMap((key) => {
    const to = preset.values[key]
    return to === undefined || settings[key] === to ? [] : [{ key, from: settings[key], to }]
  })
}

/** The settings write that applies the preset: only the values that change, with the revision the page read them at. */
export function purchasePresetPatch(preset: PurchaseSettingsPreset, settings: PurchaseSettings): PurchaseSettingsPatch {
  const values = Object.fromEntries(purchasePresetChanges(preset, settings).map(({ key, to }) => [key, to]))
  return { ...values, revision: settings.revision }
}

/** The locale key that names each setting a preset can write. */
export const PURCHASE_PRESET_LABEL_KEYS: Record<PresetKey, string> = {
  receipt_mode: 'purchaseSettings.presets.receiptMode',
}

/** The locale namespace of the options of each setting a preset can write; its keys are the option values. */
export const PURCHASE_PRESET_OPTION_NAMESPACES: Record<PresetKey, string> = {
  receipt_mode: 'purchaseSettings.receipt.options',
}
